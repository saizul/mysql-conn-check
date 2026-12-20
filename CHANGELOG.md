# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-12-20

### Added

- Readers for `mysqladmin extended-status`, `SHOW GLOBAL VARIABLES` and `SHOW FULL PROCESSLIST` output in boxed, tab-separated and vertical (`\G`) formats, from files or stdin
- PHP-FPM pool file reader (`pm`, `pm.max_children`, several pools per file)
- Checks: refused connections and peak vs `max_connections`, connections open now, aborted connects and clients, idle connections vs `wait_timeout`, long queries, lock waits, one user holding most connections, memory estimate vs RAM, PHP-FPM workers vs `max_connections`
- Suggested `my.cnf` and PHP-FPM values (never applied), text and JSON output, `--fail-on` exit codes
- `--live` prints the read-only capture commands
- Demo input builder in `examples/`
