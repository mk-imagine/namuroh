"""How long the database's commits waited on its redo writes since it
started: v$event_histogram for 'log file sync' (a commit waiting) and 'log
file parallel write' (the write itself), the buckets from 256 ms up. As
SYSTEM; one line per bucket. A bucket of N ms holds waits from N/2 to N.

  python -P /measure/redo.py"""

import os

import oracledb

password = open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip()
with oracledb.connect(user="system", password=password, dsn=os.environ["DB_DSN"]) as conn:
    cur = conn.cursor()
    cur.execute("""select event, wait_time_milli, wait_count from v$event_histogram
                   where event in ('log file sync', 'log file parallel write') and wait_time_milli >= 256
                   order by event, wait_time_milli""")
    for event, bucket, count in cur:
        print(f"{event}: {count} waits of {bucket // 2}-{bucket} ms")
    cur.execute("""select event, total_waits, round(time_waited_micro / nullif(total_waits, 0) / 1000, 1)
                   from v$system_event where event in ('log file sync', 'log file parallel write')""")
    for event, waits, avg in cur:
        print(f"{event}: {waits} waits, {avg} ms on average")
