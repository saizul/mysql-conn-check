"""Parsers for saved MySQL / MariaDB command output and PHP-FPM pool files.

Accepted formats for status, variables and processlist:

* the boxed table printed by ``mysqladmin extended-status`` and the interactive ``mysql`` client
* the tab-separated output of ``mysql -e "..." > file`` (batch mode, with or without the header)
* the vertical ``\\G`` format
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field

_BORDER = re.compile(r"^\s*\+[-+]+\+\s*$")
_ROW_HEAD = re.compile(r"^\*+\s*\d+\.\s*row\s*\*+$")
_SIZE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmgt]?)(?:i?b)?\s*$", re.IGNORECASE)
_UNITS = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3, "t": 1024**4}


class ParseError(ValueError):
    """Raised when an input file holds nothing this tool can read."""


def parse_size(text: str) -> int:
    """'4G', '3.5GiB', '512M', '1048576' -> bytes."""
    m = _SIZE.match(text)
    if not m:
        raise ValueError(f"not a size: {text!r} (examples: 4G, 2048M, 8GiB)")
    return int(float(m.group(1)) * _UNITS[m.group(2).lower()])


def _border_cuts(line: str) -> list[int] | None:
    """Positions of '+' in a table border line, or None if it is not one."""
    if not _BORDER.match(line):
        return None
    return [i for i, ch in enumerate(line) if ch == "+"]


def _slice(line: str, cuts: list[int] | None, ncols: int | None) -> list[str]:
    """Cells of a boxed table row: cut at the border's '+' columns when they line up (so a '|' inside a value
    stays in the value), otherwise split on '|'."""
    if cuts and len(line.rstrip()) == cuts[-1] + 1 and all(line[c] == "|" for c in cuts):
        return [line[a + 1 : b].strip() for a, b in itertools.pairwise(cuts)]
    s = line.strip()[1:-1]
    return [c.strip() for c in (s.split("|", ncols - 1) if ncols else s.split("|"))]


def _rows(text: str) -> list[list[str]]:
    """Split table, tab or plain two-column output into rows of cells (no header handling)."""
    rows: list[list[str]] = []
    cuts: list[int] | None = None
    for raw in text.splitlines():
        line = raw.rstrip("\r\n")
        border = _border_cuts(line)
        if border is not None:
            cuts = border
            continue
        if not line.strip():
            continue
        s = line.strip()
        if s.startswith("|") and s.endswith("|") and len(s) > 1:
            rows.append(_slice(line, cuts, None))
        elif "\t" in line:
            rows.append([c.strip() for c in line.split("\t")])
        else:
            rows.append(s.split(None, 1))
    return rows


def _vertical(text: str) -> list[dict[str, str]] | None:
    """Parse ``\\G`` output; None if the text is not in that format."""
    if not any(_ROW_HEAD.match(line.strip()) for line in text.splitlines()):
        return None
    records: list[dict[str, str]] = []
    cur: dict[str, str] | None = None
    for line in text.splitlines():
        s = line.strip()
        if _ROW_HEAD.match(s):
            cur = {}
            records.append(cur)
            continue
        if cur is not None and ":" in s:
            key, _, val = s.partition(":")
            cur[key.strip()] = val.strip()
    return records


def parse_key_values(text: str) -> dict[str, str]:
    """Status or variables output -> {lowercase name: value}."""
    vert = _vertical(text)
    out: dict[str, str] = {}
    if vert is not None:
        for rec in vert:
            name = rec.get("Variable_name")
            if name is not None:
                out[name.lower()] = rec.get("Value", "")
        if out:
            return out
    for row in _rows(text):
        if len(row) < 2 and row:
            row = [row[0], ""]
        name, value = row[0], row[1] if len(row) > 1 else ""
        if name.lower() in {"variable_name", "variable name"}:
            continue
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", name):
            continue
        out[name.lower()] = value
    if not out:
        raise ParseError("no 'name value' rows found")
    return out


@dataclass
class Process:
    id: str
    user: str
    host: str
    db: str
    command: str
    time: int
    state: str
    info: str

    @property
    def client(self) -> str:
        """Host without the source port: '10.0.0.5:51234' -> '10.0.0.5', '[::1]:4000' -> '::1'."""
        h = self.host
        if h.startswith("["):
            return h[1 : h.find("]")] if "]" in h else h
        if h.count(":") == 1:
            return h.split(":", 1)[0]
        return h


_PL_COLS = ["id", "user", "host", "db", "command", "time", "state", "info"]


def _to_process(rec: dict[str, str]) -> Process:
    def get(k: str) -> str:
        v = rec.get(k, "")
        return "" if v in {"NULL", "\\N"} else v

    try:
        t = int(float(get("time") or 0))
    except ValueError:
        t = 0
    return Process(
        id=get("id"),
        user=get("user"),
        host=get("host"),
        db=get("db"),
        command=get("command"),
        time=t,
        state=get("state"),
        info=get("info"),
    )


def parse_processlist(text: str) -> list[Process]:
    """SHOW FULL PROCESSLIST output (table, tab or \\G) -> processes."""
    vert = _vertical(text)
    if vert is not None:
        return [_to_process({k.lower(): v for k, v in rec.items()}) for rec in vert if rec]
    procs: list[Process] = []
    header: list[str] | None = None
    cuts: list[int] | None = None
    for raw in text.splitlines():
        line = raw.rstrip("\r\n")
        border = _border_cuts(line)
        if border is not None:
            cuts = border
            continue
        if not line.strip():
            continue
        s = line.strip()
        if s.startswith("|") and s.endswith("|"):
            cells = _slice(line, cuts, len(header or _PL_COLS))
        elif "\t" in line:
            cells = [c.strip() for c in line.split("\t", len(header or _PL_COLS) - 1)]
        else:
            cells = s.split(None, len(header or _PL_COLS) - 1)
        if header is None and cells and cells[0].lower() == "id":
            header = [c.lower() for c in cells]
            continue
        cols = header or _PL_COLS
        if not cells or not cells[0].isdigit():
            continue
        procs.append(_to_process(dict(zip(cols, cells, strict=False))))
    if not procs:
        raise ParseError("no processlist rows found (expected columns Id, User, Host, db, Command, Time, ...)")
    return procs


@dataclass
class Pool:
    name: str
    source: str
    pm: str = "dynamic"
    max_children: int | None = None
    settings: dict[str, str] = field(default_factory=dict)


def parse_fpm_pools(text: str, source: str) -> list[Pool]:
    """A PHP-FPM pool file -> pools. Lines starting with ';' are comments."""
    pools: list[Pool] = []
    cur: Pool | None = None
    for raw in text.splitlines():
        line = raw.split(";", 1)[0].strip()
        if not line:
            continue
        m = re.match(r"^\[([^\]]+)\]$", line)
        if m:
            name = m.group(1).strip()
            cur = None if name.lower() == "global" else Pool(name=name, source=source)
            if cur is not None:
                pools.append(cur)
            continue
        if cur is None or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip().strip("\"'")
        cur.settings[key] = val
        if key == "pm":
            cur.pm = val
        elif key == "pm.max_children":
            try:
                cur.max_children = int(val)
            except ValueError:
                cur.max_children = None
    return pools
