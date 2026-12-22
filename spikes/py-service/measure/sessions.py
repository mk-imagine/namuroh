"""Counts the runtime user's sessions as the pool-sessions spike counted them
(#193): a separate connection as SYSTEM, `select count(*) from v$session
where username = :u`, every FAST seconds for the first FAST_FOR seconds,
then every SLOW seconds, for SECONDS in all. One JSON line per sample:
{"t": wall time, "sessions": n}.

  python -P /measure/sessions.py SECONDS [FAST_FOR]"""

import json
import os
import sys
import time

import oracledb

FAST, SLOW = 0.2, 5.0


def main():
    seconds = float(sys.argv[1])
    fast_for = float(sys.argv[2]) if len(sys.argv) > 2 else 40
    with open(os.environ["ADMIN_PASSWORD_FILE"]) as f:
        password = f.read().strip()
    conn = oracledb.connect(user="system", password=password, dsn=os.environ["DB_DSN"])
    cur = conn.cursor()
    start = time.time()
    while (now := time.time()) - start < seconds:
        cur.execute("select count(*) from v$session where username = 'SVC_PYSPIKE_APP'")
        (n,) = cur.fetchone()
        print(json.dumps({"t": now, "sessions": n}), flush=True)
        time.sleep(FAST if now - start < fast_for else SLOW)


if __name__ == "__main__":
    main()
