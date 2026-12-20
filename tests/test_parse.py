from __future__ import annotations

import pytest

from conftest import BUSY, HEALTHY
from mysql_conn_check.parse import (
    ParseError,
    Process,
    parse_fpm_pools,
    parse_key_values,
    parse_processlist,
    parse_size,
)


def test_boxed_status() -> None:
    d = parse_key_values((BUSY / "status.txt").read_text())
    assert d["max_used_connections"] == "152"
    assert d["max_used_connections_time"] == "2026-12-19 21:04:11"
    assert "variable_name" not in d


def test_tab_and_vertical_variables() -> None:
    assert parse_key_values((BUSY / "variables.txt").read_text())["max_connections"] == "151"
    v = parse_key_values((HEALTHY / "variables.txt").read_text())
    assert v == {"max_connections": "151", "wait_timeout": "300", "version": "10.11.8-MariaDB-0ubuntu0.24.04.1"}


def test_plain_two_columns_and_empty_value() -> None:
    d = parse_key_values("max_connections 500\nhave_ssl\n")
    assert d == {"max_connections": "500", "have_ssl": ""}


def test_key_values_rejects_garbage() -> None:
    with pytest.raises(ParseError):
        parse_key_values("+---+\n| 1 |\n")


def test_tab_processlist() -> None:
    procs = parse_processlist((BUSY / "processlist.txt").read_text())
    assert len(procs) == 131
    assert procs[0].user == "event_scheduler" and procs[0].db == ""
    sleeping = [p for p in procs if p.command == "Sleep"]
    assert len(sleeping) == 114
    assert procs[1].client == "10.0.0.12"


def test_boxed_processlist_keeps_pipe_in_info_and_extra_columns() -> None:
    procs = parse_processlist((HEALTHY / "processlist.txt").read_text())
    assert [p.id for p in procs] == ["1", "41", "42", "43"]
    assert procs[0].time == 0  # NULL time
    assert procs[2].info.startswith("SELECT 'a|b' AS x")


def test_vertical_processlist() -> None:
    text = (
        "*************************** 1. row ***************************\n"
        "     Id: 7\n   User: app\n   Host: [::1]:5512\n     db: NULL\nCommand: Sleep\n   Time: 61\n"
        "  State: \n   Info: NULL\n"
    )
    (p,) = parse_processlist(text)
    assert (p.id, p.user, p.db, p.command, p.time, p.client) == ("7", "app", "", "Sleep", 61, "::1")


def test_processlist_rejects_garbage() -> None:
    with pytest.raises(ParseError):
        parse_processlist("hello world\n")


def test_client_host_forms() -> None:
    def mk(host: str) -> Process:
        return Process("1", "u", host, "", "Sleep", 0, "", "")

    assert mk("localhost").client == "localhost"
    assert mk("10.1.2.3:4000").client == "10.1.2.3"
    assert mk("fe80::1").client == "fe80::1"


def test_fpm_pools() -> None:
    pools = parse_fpm_pools((BUSY / "pool-shop.conf").read_text(), "shop.conf")
    assert len(pools) == 1 and pools[0].name == "shop" and pools[0].pm == "ondemand"
    assert pools[0].max_children == 80  # inline ; comment stripped
    text = "[global]\npid = /run/php.pid\n[a]\npm = static\npm.max_children = 4\n[b]\npm.max_children = x\n"
    a, b = parse_fpm_pools(text, "f")
    assert (a.name, a.pm, a.max_children, b.max_children) == ("a", "static", 4, None)


@pytest.mark.parametrize(
    ("text", "value"),
    [("4G", 4 * 1024**3), ("512m", 512 * 1024**2), ("8GiB", 8 * 1024**3), ("1.5G", int(1.5 * 1024**3)), ("100", 100)],
)
def test_parse_size(text: str, value: int) -> None:
    assert parse_size(text) == value


def test_parse_size_bad() -> None:
    with pytest.raises(ValueError):
        parse_size("lots")
