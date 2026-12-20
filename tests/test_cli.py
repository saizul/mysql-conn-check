from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import BUSY, HEALTHY, ROOT
from mysql_conn_check.cli import main


def busy_args(*extra: str) -> list[str]:
    return [
        "--status",
        str(BUSY / "status.txt"),
        "--variables",
        str(BUSY / "variables.txt"),
        "--processlist",
        str(BUSY / "processlist.txt"),
        "--fpm",
        str(BUSY / "pool-www.conf"),
        "--fpm",
        str(BUSY / "pool-shop.conf"),
        "--ram",
        "4G",
        *extra,
    ]


def test_busy_text(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(busy_args()) == 1
    out = capsys.readouterr().out
    assert "[HIGH] limit-hit: MySQL refused 37 connection(s)" in out
    assert "  max_connections = 220" in out
    assert "PHP-FPM pools: www pm=dynamic max_children=120, shop pm=ondemand max_children=80 -> total 200" in out
    assert "by user: wp_shop 102, wp_blog 26" in out


def test_busy_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(busy_args("--json")) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["counts"]["high"] == 1
    assert data["findings"][0]["severity"] == "high"
    assert data["suggested_my_cnf"] == {"max_connections": "220", "wait_timeout": "300"}
    assert data["facts"]["max_used_connections"] == 152


def test_healthy_exit_zero(capsys: pytest.CaptureFixture[str]) -> None:
    args = ["--status", str(HEALTHY / "status.txt"), "--variables", str(HEALTHY / "variables.txt")]
    assert main([*args, "--processlist", str(HEALTHY / "processlist.txt")]) == 0
    out = capsys.readouterr().out
    assert "Server version: 10.11.8-MariaDB" in out
    assert "Suggested my.cnf" not in out
    assert main([*args, "--fail-on", "info"]) == 1


def test_fail_on_high(capsys: pytest.CaptureFixture[str]) -> None:
    args = ["--status", str(HEALTHY / "status.txt"), "--variables", str(BUSY / "variables.txt")]
    assert main(args) == 0  # peak 38 of 151
    assert main(busy_args("--fail-on", "high")) == 1


def test_stdin(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO((BUSY / "processlist.txt").read_text()))
    assert main(["--processlist", "-", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["facts"]["processlist"]["client_connections"] == 130


def test_live(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--live", "--mysql-user", "admin"]) == 0
    out = capsys.readouterr().out
    assert "mysqladmin -u admin -p extended-status > status.txt" in out
    assert 'mysql -u admin -p -e "SHOW FULL PROCESSLIST" > processlist.txt' in out


def test_bad_inputs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 2
    assert main(["--status", str(tmp_path / "missing.txt")]) == 2
    junk = tmp_path / "junk.txt"
    junk.write_text("not mysql output\n")
    assert main(["--processlist", str(junk)]) == 2
    assert main(["--status", "-", "--variables", "-"]) == 2
    assert main(["--status", str(BUSY / "status.txt"), "--fpm", str(junk)]) == 2
    assert main(["--status", str(BUSY / "status.txt"), "--ram", "lots"]) == 2
    assert "mysql-conn-check:" in capsys.readouterr().err


def test_module_entry() -> None:
    r = subprocess.run(
        [sys.executable, "-m", "mysql_conn_check", "--version"],
        capture_output=True,
        text=True,
        env={"PYTHONPATH": str(ROOT / "src")},
    )
    assert r.returncode == 0 and "0.1.0" in r.stdout
