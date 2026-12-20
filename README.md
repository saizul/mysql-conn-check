# mysql-conn-check

[![CI](https://github.com/saizul/mysql-conn-check/actions/workflows/ci.yml/badge.svg)](https://github.com/saizul/mysql-conn-check/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![No dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)

Find out **why MySQL or MariaDB says `ERROR 1040 (08004): Too many connections`** and what to change, from three
read-only command outputs you can save on the server.

Raising `max_connections` is the usual first answer, and often the wrong one: the slots are usually taken by idle
connections nobody closes, by queries stuck behind a lock, or by more PHP-FPM workers than MySQL was sized for.
`mysql-conn-check` reads the saved output and tells you which of these it is:

- **Has the limit been hit?** `Connection_errors_max_connections`, `Max_used_connections` (and when) against `max_connections`
- **Idle connections** (`Sleep`) and how old they are, against `wait_timeout` (default 8 hours)
- **Long-running queries and lock waits** that keep connections busy so PHP opens more
- **Who holds the connections**: counts per user, client host and database
- **Failed connects** (`Aborted_connects`) and connections dropped without a close (`Aborted_clients`)
- **Memory per connection**: global buffers + per-connection buffers x `max_connections`, compared with RAM (`--ram`), so you do not raise the limit into the OOM killer
- **PHP-FPM workers vs MySQL**: the sum of `pm.max_children` over your pool files against `max_connections`

It then prints **suggested `my.cnf` values** (and PHP-FPM values when MySQL cannot grow), and never connects to the
database or changes anything.

## Install

```bash
pipx install git+https://github.com/saizul/mysql-conn-check
# or
pip install git+https://github.com/saizul/mysql-conn-check
```

Python 3.10+, standard library only. It does not need MySQL client libraries: it only reads text files.

## 1. Capture the inputs

`mysql-conn-check --live` prints the commands (it runs nothing):

```text
# Capture the three inputs on the database server (each asks for the MySQL root password).
# Nothing here changes the server: they are read-only commands.
mysqladmin -u root -p extended-status > status.txt
mysql -u root -p -e "SHOW GLOBAL VARIABLES" > variables.txt
mysql -u root -p -e "SHOW FULL PROCESSLIST" > processlist.txt

# Capture during the busy hour (or right after ERROR 1040) so the processlist shows the problem.
# Then run, adding your PHP-FPM pool files and the server RAM:
mysql-conn-check --status status.txt --variables variables.txt --processlist processlist.txt \
  --fpm /etc/php/*/fpm/pool.d/*.conf --ram auto
```

Capture them during the busy hour, or right after users saw the error, so the processlist shows the problem.
The tool reads the boxed tables from `mysqladmin` and the interactive client, the tab-separated output of
`mysql -e ... > file`, and the vertical `\G` format. Any input can be `-` for stdin.

## 2. Run it

```bash
mysql-conn-check --status status.txt --variables variables.txt --processlist processlist.txt \
  --fpm /etc/php/8.3/fpm/pool.d/www.conf --ram 4G
```

| Option | Meaning |
| --- | --- |
| `--status FILE` | `mysqladmin extended-status` or `SHOW GLOBAL STATUS` output |
| `--variables FILE` | `SHOW GLOBAL VARIABLES` output |
| `--processlist FILE` | `SHOW FULL PROCESSLIST` output |
| `--fpm FILE` | a PHP-FPM pool file; repeat it for every pool |
| `--ram SIZE` | server RAM (`4G`, `8192M`), or `auto` to read `/proc/meminfo` on the server |
| `--top N` | rows in each breakdown (default 5) |
| `--fail-on LEVEL` | exit 1 at `high`, `medium` (default), `low` or `info` |
| `--json` | machine-readable output for monitoring |
| `--live` | print the capture commands and exit (`--mysql-user` sets the user name in them) |

At least one of `--status`, `--variables`, `--processlist` is needed; more inputs give more checks.
Exit codes: `0` nothing at or above `--fail-on`, `1` findings, `2` bad input.

## Example

The demo inputs are invented, and look like a WordPress + WooCommerce server during a sale:

```bash
python examples/make_demo_inputs.py /tmp/mcc-demo && cd /tmp/mcc-demo
mysql-conn-check --status status.txt --variables variables.txt --processlist processlist.txt \
  --fpm pool-www.conf --fpm pool-shop.conf --ram 4G
```

```text
mysql-conn-check 0.1.0
  status: status.txt
  variables: variables.txt
  processlist: processlist.txt
  fpm: pool-www.conf, pool-shop.conf
Server version: 8.0.40-0ubuntu0.24.04.1

[HIGH] limit-hit: MySQL refused 37 connection(s) with 'ERROR 1040: Too many connections' since the server started 10d ago (status Connection_errors_max_connections).
[MED ] connected-now: 131 connections open right now (Threads_connected) out of 151.
[MED ] idle-connections: 114 of 130 client connections are idle (Sleep), 96 of them for 5 minutes or more (oldest 2h): they hold slots that new requests need. With wait_timeout 28800s (8h) MySQL keeps them that long. Usual causes: persistent connections (PDO::ATTR_PERSISTENT, mysqli 'p:' hosts), connection pools sized too large, or apps that never close their connection.
[MED ] long-queries: 7 queries have run for 10s or more (longest 6m, user reports, db shop_db). Slow queries keep connections busy, so PHP opens more: fix them first (slow query log, EXPLAIN, indexes).
[MED ] lock-waits: 6 queries are waiting on locks (state contains 'lock'): one blocking query or transaction can pile up connections until the limit is hit.
[MED ] fpm-over-mysql: PHP-FPM can run 200 workers (sum of pm.max_children) but MySQL allows 151 connections: when traffic peaks every worker may hold a connection, so the next one gets ERROR 1040. Keep max_connections above the worker total plus room for cron, backups and admin.
[LOW ] aborted-connects: 2210 of 61422 connection attempts (3.6%) failed before login (Aborted_connects): wrong passwords, a client without privileges, connect_timeout, or bots probing port 3306.
[LOW ] one-user: User 'wp_shop' holds 102 of 130 connections: that app is the one to look at. max_user_connections (now 0, 0 = no limit) can cap one app so others keep working.

Connections in the processlist: 130 (plus system threads)
  by command: Sleep 114, Query 16
  by user: wp_shop 102, wp_blog 26, reports 1, root 1
  by client host: 10.0.0.12 102, localhost 27, 10.0.0.30 1
  by database: shop_db 103, blog_db 26, (none) 1

Memory estimate: 2G global + 1.9M per connection -> 2.3G if all max_connections were busy (RAM 4G)
PHP-FPM pools: www pm=dynamic max_children=120, shop pm=ondemand max_children=80 -> total 200

Summary: 1 high, 5 medium, 2 low, 0 info

Suggested my.cnf values (review first; nothing was changed):
  [mysqld]
  max_connections = 220
  wait_timeout = 300

Note: The memory numbers are an upper-bound estimate: per-connection buffers are only allocated when a query needs them, so real use is usually far lower.
Note: wait_timeout applies to new connections only; the mysql command line client uses interactive_timeout instead, so a lower wait_timeout does not cut your own shell sessions.
Note: Short-term relief without a restart (lost on the next restart, so also put it in my.cnf): SET GLOBAL max_connections = 220;
```

Reading it: MySQL really did refuse connections, but 114 of the 130 open connections were idle, mostly from one
app, and PHP-FPM could start 200 workers against a limit of 151. Lowering `wait_timeout`, finding the persistent
connections in `wp_shop`, and fixing the long report query come before (or with) a higher `max_connections`.

## How the suggestions are made

- **`max_connections`** is raised only when the limit was hit or nearly hit, or PHP-FPM can exceed it: to the larger
  of 125% of the peak and the PHP-FPM worker total + 20, rounded up to 10. With `--ram`, it is capped at what fits
  in 80% of RAM; if even that is not enough the tool says so and suggests smaller PHP-FPM pools instead.
- **`wait_timeout = 300`** is suggested when connections have been idle for 5 minutes or more and `wait_timeout` is
  above 10 minutes. It applies to new connections only; the `mysql` shell uses `interactive_timeout` instead.
- **Memory** is an upper bound: `innodb_buffer_pool_size + innodb_log_buffer_size + key_buffer_size +
  query_cache_size + max(tmp_table_size, max_heap_table_size)` once, plus `read_buffer_size + read_rnd_buffer_size +
  sort_buffer_size + join_buffer_size + thread_stack + binlog_cache_size` per connection. Per-connection buffers
  are only allocated when a query needs them, so real use is normally much lower.
- **`SET GLOBAL max_connections = N;`** is shown for short-term relief; it is lost on restart, so put the value in
  `my.cnf` too.

## Related

- [nginx-timeout-audit](https://github.com/saizul/nginx-timeout-audit): find the timeout behind nginx 504 errors
- [wp-fatal-triage](https://github.com/saizul/wp-fatal-triage): read WordPress fatal errors and find the plugin
- [wordpress-maintenance-skills](https://github.com/saizul/wordpress-maintenance-skills): agent skills for keeping WordPress sites healthy

## License

MIT, by [Saizul Amin](https://saizul.com/).
