"""A short load: WORKERS threads, each its own user with a token signed by
the suite's issuer (k1 in /keys), each on one keep-alive connection, in
turn GET /games?limit=10, GET /picks and POST /picks, with no pause, for
SECONDS. Prints one JSON line: when it ran, the statuses, requests a second,
latencies, and the first 30 requests over 1 s (seconds into the load, status,
ms), to show whether slow ones come together.

  python -P /measure/load.py TARGET SECONDS WORKERS
  python -P /measure/load.py TARGET once     one signed-in GET /picks"""

import http.client
import json
import os
import statistics
import sys
import threading
import time
import uuid
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives import serialization


def token() -> str:
    key = serialization.load_pem_private_key(open("/keys/k1.pem", "rb").read(), password=None)
    now = int(time.time())
    claims = {"iss": os.environ["ISSUER"], "aud": "pyspike", "exp": now + 900, "iat": now,
              "namuroh_uid": str(uuid.uuid4()), "groups": ["pyspike"]}
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "k1"})


def worker(host, port, deadline, out):
    conn = http.client.HTTPConnection(host, port, timeout=30)
    auth = {"Authorization": "Bearer " + token()}
    body = json.dumps({"game_id": "game-a", "label": "load", "quantity": 1, "amount": 2}).encode()
    calls = [("GET", "/games?limit=10", None, {}), ("GET", "/picks", None, auth),
             ("POST", "/picks", body, {**auth, "Content-Type": "application/json"})]
    i = 0
    while time.time() < deadline:
        method, path, data, headers = calls[i % 3]
        i += 1
        t, wall = time.perf_counter(), time.time()
        try:
            conn.request(method, path, body=data, headers=headers)
            r = conn.getresponse()
            r.read()
            out.append((r.status, time.perf_counter() - t, wall))
        except Exception as e:
            out.append((type(e).__name__, time.perf_counter() - t, wall))
            conn.close()
            conn = http.client.HTTPConnection(host, port, timeout=30)


def main():
    target = urlsplit(sys.argv[1])
    if sys.argv[2] == "once":
        conn = http.client.HTTPConnection(target.hostname, target.port, timeout=30)
        t = time.perf_counter()
        conn.request("GET", "/picks", headers={"Authorization": "Bearer " + token()})
        r = conn.getresponse()
        r.read()
        print(json.dumps({"t": time.time(), "status": r.status, "ms": round((time.perf_counter() - t) * 1000, 1)}))
        return
    seconds, workers = float(sys.argv[2]), int(sys.argv[3])
    start = time.time()
    results: list = []
    threads = [threading.Thread(target=worker, args=(target.hostname, target.port, start + seconds, results))
               for _ in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    end = time.time()
    statuses: dict = {}
    for s, _, _ in results:
        statuses[str(s)] = statuses.get(str(s), 0) + 1
    ms = sorted(d * 1000 for _, d, _ in results)
    slow = sorted(((round(w - start, 2), s, round(d * 1000)) for s, d, w in results if d > 1),
                  key=lambda x: x[0])[:30]
    print(json.dumps({"start": start, "end": end, "requests": len(results), "statuses": statuses,
                      "per_second": round(len(results) / (end - start), 1),
                      "p50_ms": round(statistics.median(ms), 1), "p95_ms": round(ms[int(len(ms) * 0.95)], 1),
                      "max_ms": round(ms[-1], 1), "slow": slow}))


if __name__ == "__main__":
    main()
