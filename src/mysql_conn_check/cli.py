"""Command line interface: mysql-conn-check --status FILE --variables FILE --processlist FILE [options]."""

from __future__ import annotations

import argparse
import json
import sys

from mysql_conn_check import __version__
from mysql_conn_check.analyze import SEVERITY_ORDER, Report, analyze, human
from mysql_conn_check.parse import ParseError, Pool, parse_fpm_pools, parse_key_values, parse_processlist, parse_size

LABEL = {"high": "HIGH", "medium": "MED ", "low": "LOW ", "info": "INFO"}

LIVE = """# Capture the three inputs on the database server (each asks for the MySQL root password).
# Nothing here changes the server: they are read-only commands.
mysqladmin -u {u} -p extended-status > status.txt
mysql -u {u} -p -e "SHOW GLOBAL VARIABLES" > variables.txt
mysql -u {u} -p -e "SHOW FULL PROCESSLIST" > processlist.txt

# Capture during the busy hour (or right after ERROR 1040) so the processlist shows the problem.
# Then run, adding your PHP-FPM pool files and the server RAM:
mysql-conn-check --status status.txt --variables variables.txt --processlist processlist.txt \\
  --fpm /etc/php/*/fpm/pool.d/*.conf --ram auto
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="mysql-conn-check",
        description="Explain and fix 'ERROR 1040: Too many connections' from saved MySQL/MariaDB output: peak vs "
        "max_connections, idle and long-running connections, who holds them, memory per connection and PHP-FPM "
        "workers. Read-only: it prints suggested settings, never changes anything.",
    )
    p.add_argument("--status", metavar="FILE", help="output of 'mysqladmin extended-status' or SHOW GLOBAL STATUS")
    p.add_argument("--variables", metavar="FILE", help="output of SHOW GLOBAL VARIABLES")
    p.add_argument("--processlist", metavar="FILE", help="output of SHOW FULL PROCESSLIST")
    p.add_argument("--fpm", metavar="FILE", action="append", default=[], help="PHP-FPM pool file (repeatable)")
    p.add_argument("--ram", metavar="SIZE", help="server RAM, e.g. 4G, or 'auto' to read /proc/meminfo")
    p.add_argument("--top", type=int, default=5, metavar="N", help="rows per breakdown (default: 5)")
    p.add_argument(
        "--fail-on",
        choices=["high", "medium", "low", "info"],
        default="medium",
        help="exit 1 if a finding of this severity or worse exists (default: medium)",
    )
    p.add_argument("--json", action="store_true", help="JSON output")
    p.add_argument("--live", action="store_true", help="only print the commands that capture the inputs, then exit")
    p.add_argument("--mysql-user", default="root", metavar="USER", help="user name used in --live commands")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def _read(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def _ram(value: str | None) -> int | None:
    if value is None:
        return None
    if value == "auto":
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
        raise ValueError("MemTotal not found in /proc/meminfo")
    return parse_size(value)


def render(report: Report) -> str:
    f = report.facts
    out = [f"mysql-conn-check {__version__}"]
    for kind, src in report.sources.items():
        out.append(f"  {kind}: {src}")
    if f.get("version"):
        out.append(f"Server version: {f['version']}")
    out.append("")
    for x in sorted(report.findings, key=lambda x: -SEVERITY_ORDER[x.severity]):
        out.append(f"[{LABEL[x.severity]}] {x.code}: {x.message}")
    if not report.findings:
        out.append("No problems found.")
    pl = f.get("processlist")
    if pl:
        out.append("")
        out.append(f"Connections in the processlist: {pl['client_connections']} (plus system threads)")
        for title, key in (("by command", "by_command"), ("by user", "by_user"), ("by client host", "by_client_host")):
            out.append(f"  {title}: " + ", ".join(f"{k} {v}" for k, v in pl[key].items()))
        out.append("  by database: " + ", ".join(f"{k} {v}" for k, v in pl["by_db"].items()))
    mem = f.get("memory")
    if mem:
        out.append("")
        line = (
            f"Memory estimate: {human(mem['global_bytes'])} global + {human(mem['per_connection_bytes'])} per "
            f"connection -> {human(mem['worst_case_at_max_connections'])} if all max_connections were busy"
        )
        if mem.get("ram_bytes"):
            line += f" (RAM {human(mem['ram_bytes'])})"
        out.append(line)
    fpm = f.get("php_fpm")
    if fpm:
        out.append(
            "PHP-FPM pools: "
            + ", ".join(f"{p['name']} pm={p['pm']} max_children={p['max_children']}" for p in fpm["pools"])
            + f" -> total {fpm['total_max_children']}"
        )
    c = report.counts()
    out.append("")
    out.append(f"Summary: {c['high']} high, {c['medium']} medium, {c['low']} low, {c['info']} info")
    if report.suggest_mysql:
        out.append("")
        out.append("Suggested my.cnf values (review first; nothing was changed):")
        out.append("  [mysqld]")
        out.extend(f"  {k} = {v}" for k, v in report.suggest_mysql.items())
    if report.suggest_fpm:
        out.append("")
        out.append("Suggested PHP-FPM values (instead of raising max_connections):")
        out.extend(f"  {line}" for line in report.suggest_fpm)
    if report.notes:
        out.append("")
        out.extend(f"Note: {n}" for n in report.notes)
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.live:
        print(LIVE.format(u=args.mysql_user), end="")
        return 0
    if not (args.status or args.variables or args.processlist):
        print(
            "mysql-conn-check: give at least one of --status, --variables, --processlist (see --live)", file=sys.stderr
        )
        return 2
    if [args.status, args.variables, args.processlist].count("-") > 1:
        print("mysql-conn-check: only one input can be read from stdin ('-')", file=sys.stderr)
        return 2
    try:
        status = parse_key_values(_read(args.status)) if args.status else None
        variables = parse_key_values(_read(args.variables)) if args.variables else None
        procs = parse_processlist(_read(args.processlist)) if args.processlist else None
        pools: list[Pool] = []
        for path in args.fpm:
            found = parse_fpm_pools(_read(path), path)
            if not found:
                raise ParseError(f"{path}: no [pool] section found")
            pools.extend(found)
        ram = _ram(args.ram)
    except (OSError, ParseError, ValueError) as exc:
        print(f"mysql-conn-check: {exc}", file=sys.stderr)
        return 2
    report = analyze(status, variables, procs, pools, ram, top=args.top)
    report.sources = {
        k: v
        for k, v in (("status", args.status), ("variables", args.variables), ("processlist", args.processlist))
        if v
    }
    if args.fpm:
        report.sources["fpm"] = ", ".join(args.fpm)
    print(json.dumps(report.to_dict(), indent=2) if args.json else render(report))
    worst = report.worst()
    return 1 if worst is not None and SEVERITY_ORDER[worst] >= SEVERITY_ORDER[args.fail_on] else 0
