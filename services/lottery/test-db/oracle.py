"""The database the tests share, which ../test-db.sh starts, as the service's
runtime user signs in to it."""

import os
import time

import oracledb

from lottery.config import Config

CONFIG = Config.load(os.environ)
SETTINGS = CONFIG.database


def connect() -> oracledb.Connection:
    return oracledb.connect(user=SETTINGS.user, password=SETTINGS.password, dsn=SETTINGS.dsn)


def sessions(admin: oracledb.Connection) -> int:
    with admin.cursor() as cur:
        cur.execute("select count(*) from v$session where username = upper(:1) and status <> 'KILLED'", [SETTINGS.user])
        row = cur.fetchone()
        assert row is not None
        return int(row[0])


def settle(admin: oracledb.Connection, want: int, within: float = 10) -> int:
    """The runtime user's sessions once they number `want`, or in the end: a
    closed one leaves v$session a moment after."""
    until = time.monotonic() + within
    while (n := sessions(admin)) != want and time.monotonic() < until:
        time.sleep(0.2)
    return n
