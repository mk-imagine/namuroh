"""The two pools on their own, without HTTP: the service's settings (minimum
0, maximum 3, increment 1, timeout 60 s, TIMEDWAIT with a 5 s wait), and 8
callers, each in a loop: acquire, a 20 ms call in the database
(dbms_session.sleep), release. 8 threads on create_pool, then 8 tasks on
create_pool_async, SECONDS each. Prints per pool: calls, timeouts
(DPY-4005), the wait for a session (p50, p95, max) and the calls per caller,
fewest to most, which shows whether waiters are served in turn.

As the runtime user (DB_USER, DB_PASSWORD_FILE), with the service stopped,
so the cap is free.

  python -P /measure/fairness.py [SECONDS]"""

import asyncio
import json
import os
import statistics
import sys
import threading
import time

import oracledb

CALLERS, SQL = 8, "begin dbms_session.sleep(0.02); end;"


def params() -> dict:
    with open(os.environ["DB_PASSWORD_FILE"]) as f:
        password = f.read().rstrip("\r\n")
    return dict(user=os.environ["DB_USER"], password=password, dsn=os.environ["DB_DSN"],
                min=0, max=3, increment=1, timeout=60,
                getmode=oracledb.POOL_GETMODE_TIMEDWAIT, wait_timeout=5000)


def summary(name, waits, counts, timeouts, seconds):
    ms = sorted(w * 1000 for w in waits)
    return {"pool": name, "seconds": seconds, "calls": len(ms), "timeouts": timeouts,
            "wait_p50_ms": round(statistics.median(ms), 1), "wait_p95_ms": round(ms[int(len(ms) * 0.95)], 1),
            "wait_max_ms": round(ms[-1], 1), "calls_per_caller": sorted(counts)}


def threaded(seconds: float) -> dict:
    pool = oracledb.create_pool(**params())
    waits, counts, timeouts = [], [0] * CALLERS, [0]
    deadline = time.monotonic() + seconds

    def caller(i):
        while time.monotonic() < deadline:
            t = time.monotonic()
            try:
                conn = pool.acquire()
            except oracledb.Error:
                timeouts[0] += 1
                continue
            waits.append(time.monotonic() - t)
            with conn, conn.cursor() as cur:
                cur.execute(SQL)
            counts[i] += 1

    threads = [threading.Thread(target=caller, args=(i,)) for i in range(CALLERS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    pool.close(force=True)
    return summary("create_pool, 8 threads", waits, counts, timeouts[0], seconds)


async def tasks(seconds: float) -> dict:
    pool = oracledb.create_pool_async(**params())
    waits, counts, timeouts = [], [0] * CALLERS, [0]
    deadline = time.monotonic() + seconds

    async def caller(i):
        while time.monotonic() < deadline:
            t = time.monotonic()
            try:
                conn = await pool.acquire()
            except oracledb.Error:
                timeouts[0] += 1
                continue
            waits.append(time.monotonic() - t)
            async with conn:
                await conn.cursor().execute(SQL)
            counts[i] += 1

    await asyncio.gather(*(caller(i) for i in range(CALLERS)))
    await pool.close(force=True)
    return summary("create_pool_async, 8 tasks", waits, counts, timeouts[0], seconds)


def main():
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 20
    print(json.dumps(threaded(seconds)), flush=True)
    print(json.dumps(asyncio.run(tasks(seconds))), flush=True)


if __name__ == "__main__":
    main()
