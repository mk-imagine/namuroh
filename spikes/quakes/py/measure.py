"""The Rust pool's sessions, counted in v$session from a separate SYSTEM
connection, as spikes/pool-sessions counted Python's and Node's, while the
service's job runs beside requests. Each line printed is one JSON record.

Phases: start (5 s), load (LOAD_S, WORKERS threads reading GET /quakes with
filters), idle (IDLE_S), one request, idle again (IDLE_S)."""
import json
import os
import random
import statistics
import threading
import time
import urllib.error
import urllib.request

import oracledb

SVC = os.environ.get("QUAKES_URL", "http://quakes:8080")
USER = os.environ.get("APP_USER", "SVC_QUAKES_APP")
LOAD_S = float(os.environ.get("LOAD_S", "60"))
IDLE_S = float(os.environ.get("IDLE_S", "180"))
WORKERS = int(os.environ.get("WORKERS", "8"))
T0 = time.monotonic()
admin = oracledb.connect(user="system", password=os.environ["ADMIN_PASSWORD"], dsn=os.environ["DB_DSN"])
lock = threading.Lock()


def log(**rec):
    print(json.dumps({"t": round(time.monotonic() - T0, 1), **rec}), flush=True)


def sessions():
    with lock, admin.cursor() as cur:
        cur.execute("select count(*) from v$session where username = :u", u=USER)
        return cur.fetchone()[0]


def pool():
    try:
        with urllib.request.urlopen(SVC + "/healthz", timeout=5) as r:
            return json.load(r)
    except Exception as e:  # noqa: BLE001 - recorded, not raised
        return {"error": str(e)}


FILTERS = ["", "?min_magnitude=4.5", "?min_latitude=30&max_latitude=45&min_longitude=-130&max_longitude=-110",
           "?min_longitude=170&max_longitude=-170", "?limit=500", "?min_magnitude=2.5&limit=10"]


def get(path):
    t = time.monotonic()
    try:
        with urllib.request.urlopen(SVC + "/quakes" + path, timeout=30) as r:
            r.read()
            return r.status, time.monotonic() - t
    except urllib.error.HTTPError as e:
        return e.code, time.monotonic() - t
    except Exception:  # noqa: BLE001
        return 0, time.monotonic() - t


def phase(name, seconds, every):
    end = time.monotonic() + seconds
    peak, last = 0, None
    while time.monotonic() < end:
        n = sessions()
        peak = max(peak, n)
        if n != last:
            log(phase=name, sessions=n, pool=pool())
            last = n
        time.sleep(every)
    log(phase=name, end=True, peak=peak, sessions=sessions(), pool=pool())


log(phase="start", sessions=sessions(), pool=pool())
phase("start", 5, 0.5)

results, stop = [], threading.Event()


def worker():
    while not stop.is_set():
        results.append(get(random.choice(FILTERS)))


threads = [threading.Thread(target=worker) for _ in range(WORKERS)]
for t in threads:
    t.start()
phase("load", LOAD_S, 0.2)
stop.set()
for t in threads:
    t.join()
lat = sorted(d for s, d in results if s == 200)
codes = {}
for s, _ in results:
    codes[s] = codes.get(s, 0) + 1
log(phase="load", requests=len(results), statuses=codes,
    p50_ms=round(statistics.median(lat) * 1000, 1) if lat else None,
    p95_ms=round(lat[int(len(lat) * 0.95)] * 1000, 1) if lat else None,
    per_s=round(len(results) / LOAD_S, 1))
phase("idle", IDLE_S, 1)
s, d = get("")
log(phase="one", status=s, ms=round(d * 1000, 1), sessions=sessions(), pool=pool())
phase("idle-again", IDLE_S, 1)
