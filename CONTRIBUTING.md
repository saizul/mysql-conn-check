# Contributing to mysql-conn-check

Thanks for helping out.

## Development setup

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
ruff check . && ruff format --check . && mypy && pytest
```

All four must pass; CI runs them on Python 3.10 to 3.13. Tests never connect to a database or the internet.

## Data

The files in `tests/fixtures/` are invented. Never paste real processlist output into an issue: the `Info` column
can contain customer data. Replace user names, hosts and query text first.

## Good first issues

- `performance_schema` / `sys.processlist` input
- MariaDB thread pool settings (`thread_handling=pool-of-threads`)
- ProxySQL / pgbouncer-style pooler configs in front of MySQL
- Node.js and Java connection pool configs (pool size per app instance)

## Pull requests

- One change per PR, with a test.
- Update `CHANGELOG.md` under *Unreleased*.
- Keep the tool dependency-free (standard library only).
