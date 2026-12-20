"""Write invented MySQL output files that look like a WordPress + WooCommerce server hitting ERROR 1040.

usage: python examples/make_demo_inputs.py OUTDIR

Creates status.txt (mysqladmin boxed table), variables.txt and processlist.txt (mysql batch, tab separated)
and two PHP-FPM pool files. All names, hosts and numbers are made up.
"""

from __future__ import annotations

import os
import sys

STATUS = {
    "Aborted_clients": "1840",
    "Aborted_connects": "2210",
    "Connection_errors_max_connections": "37",
    "Connections": "61422",
    "Max_used_connections": "152",
    "Max_used_connections_time": "2026-12-19 21:04:11",
    "Threads_cached": "8",
    "Threads_connected": "131",
    "Threads_created": "4120",
    "Threads_running": "9",
    "Uptime": "864000",
}

VARIABLES = {
    "binlog_cache_size": "32768",
    "innodb_buffer_pool_size": "2147483648",
    "innodb_log_buffer_size": "16777216",
    "interactive_timeout": "28800",
    "join_buffer_size": "262144",
    "key_buffer_size": "8388608",
    "max_connections": "151",
    "max_heap_table_size": "16777216",
    "max_user_connections": "0",
    "read_buffer_size": "131072",
    "read_rnd_buffer_size": "262144",
    "sort_buffer_size": "262144",
    "thread_stack": "1048576",
    "tmp_table_size": "16777216",
    "version": "8.0.40-0ubuntu0.24.04.1",
    "wait_timeout": "28800",
}

POOL_WWW = """; invented pool for the demo
[www]
user = www-data
group = www-data
listen = /run/php/php8.3-fpm.sock
pm = dynamic
pm.max_children = 120
pm.start_servers = 10
pm.min_spare_servers = 5
pm.max_spare_servers = 20
"""

POOL_SHOP = """[shop]
user = shop
group = shop
listen = /run/php/php8.3-fpm-shop.sock
pm = ondemand
pm.max_children = 80 ; raised during the sale
pm.process_idle_timeout = 10s
"""


def boxed(rows: dict[str, str]) -> str:
    w1 = max(len("Variable_name"), *(len(k) for k in rows))
    w2 = max(len("Value"), *(len(v) for v in rows.values()))
    line = f"+-{'-' * w1}-+-{'-' * w2}-+"
    out = [line, f"| {'Variable_name'.ljust(w1)} | {'Value'.ljust(w2)} |", line]
    out += [f"| {k.ljust(w1)} | {v.ljust(w2)} |" for k, v in rows.items()]
    out.append(line)
    return "\n".join(out) + "\n"


def processlist() -> str:
    rows = ["Id\tUser\tHost\tdb\tCommand\tTime\tState\tInfo"]
    rows.append("5\tevent_scheduler\tlocalhost\tNULL\tDaemon\t864000\tWaiting on empty queue\tNULL")
    pid = 1000
    # 96 idle WordPress connections left open by a persistent-connection plugin
    for i in range(96):
        pid += 1
        rows.append(f"{pid}\twp_shop\t10.0.0.12:{40000 + i}\tshop_db\tSleep\t{300 + i * 97}\t\tNULL")
    # 18 idle blog connections, short ages
    for i in range(18):
        pid += 1
        rows.append(f"{pid}\twp_blog\tlocalhost\tblog_db\tSleep\t{2 + i}\t\tNULL")
    # busy queries, some waiting on a lock behind one long report
    pid += 1
    rows.append(
        f"{pid}\treports\t10.0.0.30:51544\tshop_db\tQuery\t412\tSending data\t"
        "SELECT o.ID, SUM(m.meta_value) FROM wp_posts o JOIN wp_postmeta m ON m.post_id = o.ID GROUP BY o.ID"
    )
    for i in range(6):
        pid += 1
        rows.append(
            f"{pid}\twp_shop\t10.0.0.12:{41000 + i}\tshop_db\tQuery\t{38 - i}\tWaiting for table metadata lock\t"
            "ALTER TABLE wp_wc_orders ADD INDEX idx_status (status)"
            if i == 0
            else f"{pid}\twp_shop\t10.0.0.12:{41000 + i}\tshop_db\tQuery\t{38 - i}\tWaiting for table metadata lock\t"
            f"SELECT * FROM wp_wc_orders WHERE id = {9000 + i}"
        )
    for _ in range(8):
        pid += 1
        rows.append(f"{pid}\twp_blog\tlocalhost\tblog_db\tQuery\t0\texecuting\tSELECT option_value FROM wp_options")
    pid += 1
    rows.append(f"{pid}\troot\tlocalhost\tNULL\tQuery\t0\tinit\tSHOW FULL PROCESSLIST")
    return "\n".join(rows) + "\n"


def main() -> None:
    out = sys.argv[1] if len(sys.argv) > 1 else "demo-inputs"
    os.makedirs(out, exist_ok=True)
    files = {
        "status.txt": boxed(STATUS),
        "variables.txt": "Variable_name\tValue\n" + "".join(f"{k}\t{v}\n" for k, v in VARIABLES.items()),
        "processlist.txt": processlist(),
        "pool-www.conf": POOL_WWW,
        "pool-shop.conf": POOL_SHOP,
    }
    for name, text in files.items():
        with open(os.path.join(out, name), "w", encoding="utf-8") as fh:
            fh.write(text)
    print(f"wrote {', '.join(files)} to {out}")


if __name__ == "__main__":
    main()
