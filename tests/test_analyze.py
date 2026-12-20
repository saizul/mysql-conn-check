from __future__ import annotations

from conftest import BUSY, HEALTHY
from mysql_conn_check.analyze import analyze, human, human_secs
from mysql_conn_check.parse import Process, parse_fpm_pools, parse_key_values, parse_processlist


def load(d, fpm: bool = True):  # type: ignore[no-untyped-def]
    pools = []
    if fpm:
        for name in ("pool-www.conf", "pool-shop.conf"):
            pools += parse_fpm_pools((d / name).read_text(), name)
    return (
        parse_key_values((d / "status.txt").read_text()),
        parse_key_values((d / "variables.txt").read_text()),
        parse_processlist((d / "processlist.txt").read_text()),
        pools,
    )


def codes(report) -> set[str]:  # type: ignore[no-untyped-def]
    return {f.code for f in report.findings}


def test_busy_server() -> None:
    s, v, p, pools = load(BUSY)
    r = analyze(s, v, p, pools, ram=4 * 1024**3)
    assert r.worst() == "high"
    assert {"limit-hit", "idle-connections", "long-queries", "lock-waits", "fpm-over-mysql", "one-user"} <= codes(r)
    assert "limit-reached" not in codes(r)  # covered by limit-hit
    assert r.suggest_mysql == {"max_connections": "220", "wait_timeout": "300"}
    assert r.facts["processlist"]["by_user"]["wp_shop"] == 102
    assert r.facts["php_fpm"]["total_max_children"] == 200
    assert r.facts["memory"]["per_connection_bytes"] == 1998848


def test_healthy_server() -> None:
    s = parse_key_values((HEALTHY / "status.txt").read_text())
    v = parse_key_values((HEALTHY / "variables.txt").read_text())
    p = parse_processlist((HEALTHY / "processlist.txt").read_text())
    r = analyze(s, v, p, [], ram=None)
    assert r.worst() in {"info", "low"}
    assert "peak" in codes(r)
    assert r.facts["processlist"]["client_connections"] == 3  # system user excluded
    assert not r.suggest_mysql
    assert "memory" not in r.facts  # no buffer variables given


def test_limit_reached_without_error_counter() -> None:
    r = analyze({"max_used_connections": "152"}, {"max_connections": "151"}, None, [], None)
    assert "limit-reached" in codes(r)
    assert r.suggest_mysql["max_connections"] == "190"
    assert any("SET GLOBAL max_connections = 190" in n for n in r.notes)


def test_limit_near() -> None:
    r = analyze({"max_used_connections": "140"}, {"max_connections": "151"}, None, [], None)
    assert "limit-near" in codes(r)
    assert r.worst() == "medium"


def test_memory_caps_suggestion() -> None:
    v = {
        "max_connections": "500",
        "innodb_buffer_pool_size": str(3 * 1024**3),
        "sort_buffer_size": str(8 * 1024**2),
        "join_buffer_size": str(8 * 1024**2),
    }
    r = analyze({"max_used_connections": "500"}, v, None, [], ram=4 * 1024**3)
    assert "memory-peak" in codes(r)
    mem = r.facts["memory"]
    assert mem["max_connections_within_80pct_ram"] < 500
    assert "max_connections" not in r.suggest_mysql  # cannot raise
    assert any("would not fit in RAM" in n for n in r.notes)


def test_memory_worst_case_medium() -> None:
    v = {"max_connections": "1000", "innodb_buffer_pool_size": str(1024**3), "sort_buffer_size": str(4 * 1024**2)}
    r = analyze({"max_used_connections": "50"}, v, None, [], ram=2 * 1024**3)
    assert "memory-worst-case" in codes(r)


def test_fpm_fits() -> None:
    pools = parse_fpm_pools("[www]\npm.max_children = 20\n", "www.conf")
    r = analyze(None, {"max_connections": "151"}, None, pools, None)
    assert "fpm-ok" in codes(r)


def test_fpm_suggestion_when_cannot_raise() -> None:
    pools = parse_fpm_pools("[www]\npm.max_children = 300\n", "www.conf")
    v = {"max_connections": "100", "innodb_buffer_pool_size": str(3 * 1024**3), "sort_buffer_size": str(64 * 1024**2)}
    r = analyze({"max_used_connections": "40"}, v, None, pools, ram=4 * 1024**3)
    assert "fpm-over-mysql" in codes(r)
    assert r.suggest_fpm and "pm.max_children = 80" in r.suggest_fpm[0]


def test_one_user_needs_several_users() -> None:
    procs = [Process(str(i), "app", "localhost", "db", "Sleep", 1, "", "") for i in range(30)]
    r = analyze(None, None, procs, [], None)
    assert "one-user" not in codes(r)


def test_helpers() -> None:
    assert human(1536) == "1.5K"
    assert human(2 * 1024**3) == "2G"
    assert human(512) == "512"
    assert [human_secs(x) for x in (5, 600, 7200, 200000)] == ["5s", "10m", "2h", "2d"]
