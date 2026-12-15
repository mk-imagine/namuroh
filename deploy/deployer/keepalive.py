#!/usr/bin/env python3
"""The keep-alive's sign-in (ADR 0001, #90), run by keepalive.sh in the
release's migrate image, which carries python-oracledb.

Signs in as `keepalive`, a user that can only sign in, and runs one query,
so Always Free never stops the database for want of activity. DB_DSN comes
from the environment, and the password on stdin, so it's never in an
argument, a variable or a file the container keeps.

A refused or dropped connection means "wait and retry" (ADR 0010): a full
database drops a new sign-in with no Oracle error (DPY-4011), and the
keep-alive's session is borrowed. It tries ATTEMPTS times, waiting longer
each time. A refusal that a retry can't fix (a wrong password, a locked or
expired account, no CREATE SESSION) ends it at once.

Exit codes: 0 the query ran; 1 it didn't, after every attempt; 2 refused for
good. Its output names no secret.
"""

from __future__ import annotations

import os
import re
import sys
import time
from collections.abc import Callable

USER = "keepalive"
QUERY = "select 1 from dual"
ATTEMPTS = 8
# Seconds to wait after each failed attempt: about 4 minutes in all, plus
# each attempt's own connect timeout.
WAITS = (5, 10, 20, 40, 60, 60, 60)
CONNECT_TIMEOUT = 20
# Wrong user or password; account locked; no CREATE SESSION; password
# expired. Retrying these changes nothing.
FATAL = {"ORA-01017", "ORA-28000", "ORA-01045", "ORA-28001"}
CODE = re.compile(r"\b(?:ORA|DPY)-\d{4,5}\b")


def code_of(error: BaseException) -> str:
    """The error's Oracle or driver code, such as DPY-4011, or ''."""
    m = CODE.search(str(error))
    return m.group(0) if m else ""


def keep_alive(connect: Callable[[], object], sleep: Callable[[float], None] = time.sleep,
               attempts: int = ATTEMPTS, waits: tuple[int, ...] = WAITS, say=print) -> int:
    """Signs in through `connect` and runs the query, retrying as above."""
    for attempt in range(1, attempts + 1):
        try:
            with connect() as conn, conn.cursor() as cur:
                cur.execute(QUERY)
                row = cur.fetchone()
            if row is None or row[0] != 1:
                raise RuntimeError(f"{QUERY} returned {row!r}")
            say(f"keepalive: signed in as {USER} and ran {QUERY!r} (attempt {attempt})")
            return 0
        except Exception as e:  # noqa: BLE001 - every failure is reported and retried
            code = code_of(e)
            first_line = str(e).splitlines()[0] if str(e) else type(e).__name__
            say(f"keepalive: attempt {attempt} of {attempts} failed: {first_line}")
            if code in FATAL:
                say(f"keepalive: {code} won't change on a retry; giving up")
                return 2
            if attempt < attempts:
                sleep(waits[min(attempt - 1, len(waits) - 1)])
    say(f"keepalive: no attempt succeeded in {attempts}")
    return 1


def main() -> int:
    import oracledb

    password = sys.stdin.read().removesuffix("\n").removesuffix("\r")
    if not password:
        print("keepalive: no password on stdin", file=sys.stderr)
        return 2
    dsn = os.environ["DB_DSN"]
    return keep_alive(lambda: oracledb.connect(user=USER, password=password, dsn=dsn,
                                               tcp_connect_timeout=CONNECT_TIMEOUT))


if __name__ == "__main__":
    sys.exit(main())
