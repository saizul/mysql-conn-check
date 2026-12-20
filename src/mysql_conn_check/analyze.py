"""Turn parsed status, variables, processlist and PHP-FPM pools into findings and suggestions."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from mysql_conn_check.parse import Pool, Process

SEVERITY_ORDER = {"info": 0, "low": 1, "medium": 2, "high": 3}

# Buffers MySQL may allocate once per connection (worst case, each fully used).
PER_CONN_VARS = [
    "read_buffer_size",
    "read_rnd_buffer_size",
    "sort_buffer_size",
    "join_buffer_size",
    "thread_stack",
    "binlog_cache_size",
]
# Buffers allocated once for the whole server.
GLOBAL_VARS = [
    "innodb_buffer_pool_size",
    "innodb_log_buffer_size",
    "key_buffer_size",
    "query_cache_size",
    "aria_pagecache_buffer_size",
]
SYSTEM_USERS = {"event_scheduler", "system user", "unauthenticated user"}


@dataclass
class Finding:
    severity: str
    code: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"severity": self.severity, "code": self.code, "message": self.message}


@dataclass
class Report:
    sources: dict[str, str] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)
    suggest_mysql: dict[str, str] = field(default_factory=dict)
    suggest_fpm: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def add(self, severity: str, code: str, message: str) -> None:
        self.findings.append(Finding(severity, code, message))

    def worst(self) -> str | None:
        if not self.findings:
            return None
        return max((f.severity for f in self.findings), key=lambda s: SEVERITY_ORDER[s])

    def counts(self) -> dict[str, int]:
        c = Counter(f.severity for f in self.findings)
        return {k: c.get(k, 0) for k in ("high", "medium", "low", "info")}

    def to_dict(self) -> dict[str, Any]:
        return {
            "sources": self.sources,
            "facts": self.facts,
            "counts": self.counts(),
            "findings": [f.to_dict() for f in sorted(self.findings, key=lambda f: -SEVERITY_ORDER[f.severity])],
            "suggested_my_cnf": self.suggest_mysql,
            "suggested_fpm": self.suggest_fpm,
            "notes": self.notes,
        }


def _int(d: dict[str, str], key: str) -> int | None:
    v = d.get(key)
    if v is None or v == "":
        return None
    try:
        return int(float(v))
    except ValueError:
        return None


def human(n: float) -> str:
    """Bytes -> '1.5G' style (binary units)."""
    for unit in ("", "K", "M", "G", "T"):
        if abs(n) < 1024 or unit == "T":
            return f"{n:.0f}{unit}" if unit == "" else f"{n:.1f}{unit}".replace(".0", "")
        n /= 1024
    return f"{n:.1f}T"  # pragma: no cover


def human_secs(s: int) -> str:
    if s < 120:
        return f"{s}s"
    if s < 7200:
        return f"{s // 60}m"
    if s < 172800:
        return f"{s // 3600}h"
    return f"{s // 86400}d"


def analyze(
    status: dict[str, str] | None,
    variables: dict[str, str] | None,
    procs: list[Process] | None,
    pools: list[Pool],
    ram: int | None,
    top: int = 5,
) -> Report:
    r = Report()
    status = status or {}
    variables = variables or {}

    max_conn = _int(variables, "max_connections")
    max_used = _int(status, "max_used_connections")
    connected = _int(status, "threads_connected")
    uptime = _int(status, "uptime")
    wait_timeout = _int(variables, "wait_timeout")
    max_user_conn = _int(variables, "max_user_connections")
    r.facts.update(
        {
            "version": variables.get("version"),
            "max_connections": max_conn,
            "max_used_connections": max_used,
            "max_used_connections_time": status.get("max_used_connections_time"),
            "threads_connected": connected,
            "threads_running": _int(status, "threads_running"),
            "uptime_seconds": uptime,
            "wait_timeout": wait_timeout,
            "max_user_connections": max_user_conn,
        }
    )

    # 1. Has the limit been hit?
    refused = _int(status, "connection_errors_max_connections")
    if refused:
        since = f" since the server started {human_secs(uptime)} ago" if uptime else " since the server started"
        r.add(
            "high",
            "limit-hit",
            f"MySQL refused {refused} connection(s) with 'ERROR 1040: Too many connections'{since} "
            "(status Connection_errors_max_connections).",
        )
    if max_conn and max_used is not None:
        pct = 100.0 * max_used / max_conn
        r.facts["peak_percent"] = round(pct, 1)
        when = status.get("max_used_connections_time")
        when_txt = f" at {when}" if when else ""
        if max_used >= max_conn:
            if not refused:
                r.add(
                    "high",
                    "limit-reached",
                    f"Peak connections {max_used}{when_txt} reached max_connections {max_conn}: new clients got "
                    "ERROR 1040 at that moment (one extra slot is kept for an admin account).",
                )
        elif pct >= 85:
            r.add(
                "medium",
                "limit-near",
                f"Peak connections {max_used}{when_txt} used {pct:.0f}% of max_connections {max_conn}.",
            )
        else:
            r.add("info", "peak", f"Peak connections {max_used} of max_connections {max_conn} ({pct:.0f}%).")
    if max_conn and connected is not None and connected >= 0.85 * max_conn:
        r.add(
            "medium" if connected < max_conn else "high",
            "connected-now",
            f"{connected} connections open right now (Threads_connected) out of {max_conn}.",
        )

    # 2. Aborted connects / clients.
    conns = _int(status, "connections")
    aborted_c = _int(status, "aborted_connects")
    if conns and aborted_c is not None and aborted_c > 0:
        pct = 100.0 * aborted_c / conns
        sev = "medium" if pct >= 5 else "low" if pct >= 1 else "info"
        r.add(
            sev,
            "aborted-connects",
            f"{aborted_c} of {conns} connection attempts ({pct:.1f}%) failed before login (Aborted_connects): "
            "wrong passwords, a client without privileges, connect_timeout, or bots probing port 3306.",
        )
    aborted_cl = _int(status, "aborted_clients")
    if conns and aborted_cl and 100.0 * aborted_cl / conns >= 5:
        r.add(
            "low",
            "aborted-clients",
            f"{aborted_cl} connections ({100.0 * aborted_cl / conns:.1f}%) were dropped without a proper close "
            "(Aborted_clients): PHP workers killed mid-request, or idle connections cut by wait_timeout.",
        )

    # 3. Processlist breakdown.
    sleep_old = 0
    if procs is not None:
        clients = [p for p in procs if p.user not in SYSTEM_USERS and p.command not in {"Daemon", "Binlog Dump"}]
        cmd = Counter(p.command or "?" for p in clients)
        sleeping = [p for p in clients if p.command == "Sleep"]
        r.facts["processlist"] = {
            "total": len(procs),
            "client_connections": len(clients),
            "by_command": dict(cmd.most_common()),
            "by_user": dict(Counter(p.user for p in clients).most_common(top)),
            "by_client_host": dict(Counter(p.client for p in clients).most_common(top)),
            "by_db": dict(Counter(p.db or "(none)" for p in clients).most_common(top)),
        }
        if sleeping:
            ages = sorted(p.time for p in sleeping)
            sleep_old = sum(1 for t in ages if t >= 300)
            median = ages[len(ages) // 2]
            r.facts["sleeping"] = {"count": len(sleeping), "median_age": median, "oldest_age": ages[-1]}
            share = len(sleeping) / max(len(clients), 1)
            if sleep_old and (sleep_old >= 10 or share >= 0.5):
                wt = (
                    f" With wait_timeout {wait_timeout}s ({human_secs(wait_timeout)}) MySQL keeps them that long."
                    if wait_timeout
                    else ""
                )
                r.add(
                    "medium",
                    "idle-connections",
                    f"{len(sleeping)} of {len(clients)} client connections are idle (Sleep), {sleep_old} of them for "
                    f"5 minutes or more (oldest {human_secs(ages[-1])}): they hold slots that new requests need.{wt} "
                    "Usual causes: persistent connections (PDO::ATTR_PERSISTENT, mysqli 'p:' hosts), connection "
                    "pools sized too large, or apps that never close their connection.",
                )
            else:
                r.add("info", "idle", f"{len(sleeping)} idle (Sleep) connections, oldest {human_secs(ages[-1])}.")
        busy = [p for p in clients if p.command == "Query"]
        long_q = [p for p in busy if p.time >= 10]
        if long_q:
            worst = max(long_q, key=lambda p: p.time)
            r.add(
                "medium",
                "long-queries",
                f"{len(long_q)} quer{'y has' if len(long_q) == 1 else 'ies have'} run for 10s or more (longest "
                f"{human_secs(worst.time)}, user {worst.user}, db {worst.db or '-'}). Slow queries keep "
                "connections busy, so PHP opens more: fix them first (slow query log, EXPLAIN, indexes).",
            )
        locked = [p for p in busy if "lock" in p.state.lower()]
        if len(locked) >= 3:
            r.add(
                "medium",
                "lock-waits",
                f"{len(locked)} queries are waiting on locks (state contains 'lock'): one blocking query or "
                "transaction can pile up connections until the limit is hit.",
            )
        users = Counter(p.user for p in clients)
        if clients and len(users) > 1:
            u, n = users.most_common(1)[0]
            if n >= 20 and n / len(clients) >= 0.6:
                r.add(
                    "low",
                    "one-user",
                    f"User '{u}' holds {n} of {len(clients)} connections: that app is the one to look at. "
                    f"max_user_connections (now {max_user_conn or 0}, 0 = no limit) can cap one app so others keep "
                    "working.",
                )

    # 4. Memory estimate.
    per_conn = sum(_int(variables, v) or 0 for v in PER_CONN_VARS)
    tmp = max(_int(variables, "tmp_table_size") or 0, _int(variables, "max_heap_table_size") or 0)
    global_mem = sum(_int(variables, v) or 0 for v in GLOBAL_VARS) + tmp
    have_mem = per_conn > 0 and _int(variables, "innodb_buffer_pool_size") is not None
    affordable: int | None = None
    if have_mem:
        r.facts["memory"] = {
            "global_bytes": global_mem,
            "per_connection_bytes": per_conn,
            "worst_case_at_max_connections": global_mem + per_conn * (max_conn or 0),
            "at_peak": global_mem + per_conn * (max_used or 0),
            "ram_bytes": ram,
        }
        if ram:
            affordable = max(0, int((ram * 0.8 - global_mem) // per_conn))
            r.facts["memory"]["max_connections_within_80pct_ram"] = affordable
            worst_mem = global_mem + per_conn * (max_conn or 0)
            if max_used and global_mem + per_conn * max_used > 0.9 * ram:
                r.add(
                    "high",
                    "memory-peak",
                    f"At the peak of {max_used} connections MySQL buffers could reach "
                    f"{human(global_mem + per_conn * max_used)} of {human(ram)} RAM: raising max_connections "
                    "risks the out-of-memory killer. Reduce per-connection buffers or add RAM.",
                )
            elif max_conn and worst_mem > ram:
                r.add(
                    "medium",
                    "memory-worst-case",
                    f"If all {max_conn} connections used their buffers at once MySQL could need {human(worst_mem)} "
                    f"(global {human(global_mem)} + {human(per_conn)} each) but the server has {human(ram)}. "
                    f"About {affordable} connections fit in 80% of RAM.",
                )
        else:
            r.notes.append("Pass --ram (e.g. --ram 4G) to compare the memory estimate with the server's RAM.")
        r.notes.append(
            "The memory numbers are an upper-bound estimate: per-connection buffers are only allocated when a "
            "query needs them, so real use is usually far lower."
        )

    # 5. PHP-FPM workers vs MySQL limit.
    if pools:
        known = [p for p in pools if p.max_children is not None]
        total = sum(p.max_children or 0 for p in known)
        r.facts["php_fpm"] = {
            "pools": [{"name": p.name, "source": p.source, "pm": p.pm, "max_children": p.max_children} for p in pools],
            "total_max_children": total,
        }
        missing = [p.name for p in pools if p.max_children is None]
        if missing:
            r.add(
                "low",
                "fpm-no-max-children",
                f"Pool(s) without pm.max_children: {', '.join(missing)} (PHP-FPM refuses to start without it, "
                "so the value is probably set in another file).",
            )
        if max_conn and total:
            if total > max_conn - 1:
                r.add(
                    "medium",
                    "fpm-over-mysql",
                    f"PHP-FPM can run {total} workers (sum of pm.max_children) but MySQL allows {max_conn} "
                    "connections: when traffic peaks every worker may hold a connection, so the next one gets "
                    "ERROR 1040. Keep max_connections above the worker total plus room for cron, backups and admin.",
                )
            else:
                r.add(
                    "info",
                    "fpm-ok",
                    f"PHP-FPM worker total {total} fits under max_connections {max_conn}.",
                )

    # 6. Suggestions (printed, never applied).
    _suggest(r, max_conn, max_used, wait_timeout, sleep_old, pools, affordable, refused)
    return r


def _suggest(
    r: Report,
    max_conn: int | None,
    max_used: int | None,
    wait_timeout: int | None,
    sleep_old: int,
    pools: list[Pool],
    affordable: int | None,
    refused: int | None,
) -> None:
    fpm_total = sum(p.max_children or 0 for p in pools)
    hit = any(f.code in {"limit-hit", "limit-reached", "limit-near", "fpm-over-mysql"} for f in r.findings)
    if max_conn and hit:
        want = max(math.ceil((max_used or 0) * 1.25), fpm_total + 20 if fpm_total else 0, max_conn)
        want = int(math.ceil(want / 10.0) * 10)
        if affordable is not None and want > affordable:
            r.notes.append(
                f"Raising max_connections to {want} would not fit in RAM (about {affordable} fit): first cut idle "
                "connections and slow queries, or lower per-connection buffers."
            )
            want = max(max_conn, int(affordable // 10 * 10))
        if want > max_conn:
            r.suggest_mysql["max_connections"] = str(want)
    if sleep_old and (wait_timeout is None or wait_timeout > 600):
        r.suggest_mysql["wait_timeout"] = "300"
        r.notes.append(
            "wait_timeout applies to new connections only; the mysql command line client uses interactive_timeout "
            "instead, so a lower wait_timeout does not cut your own shell sessions."
        )
    if refused or any(f.code == "limit-reached" for f in r.findings):
        r.notes.append(
            "Short-term relief without a restart (lost on the next restart, so also put it in my.cnf): "
            f"SET GLOBAL max_connections = {r.suggest_mysql.get('max_connections', max_conn or 'N')};"
        )
    if pools and max_conn and fpm_total > max_conn - 1 and "max_connections" not in r.suggest_mysql:
        share = max(1, (max_conn - 20) // max(len(pools), 1))
        for p in pools:
            if p.max_children and p.max_children > share:
                r.suggest_fpm.append(f"[{p.name}] pm.max_children = {share}   ; was {p.max_children} ({p.source})")
