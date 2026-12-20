"""Whether the database's own check would catch what Python's re lets
through: Oracle's regexp_like, as the spike's check constraints use it,
against values ending in a newline. As SYSTEM; prints one line each.

  python -P /measure/regexp.py"""

import os

import oracledb

password = open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip()
with oracledb.connect(user="system", password=password, dsn=os.environ["DB_DSN"]) as conn:
    cur = conn.cursor()
    for label, value in (("game-a", "game-a"), ("game-a + LF", "game-a\n"), ("game-a + CRLF", "game-a\r\n")):
        cur.execute("select count(*) from dual where regexp_like(:v, '^[a-z0-9-]{1,32}$')", v=value)
        print(f"regexp_like({label}, '^[a-z0-9-]{{1,32}}$'): {'matches' if cur.fetchone()[0] else 'no match'}")
