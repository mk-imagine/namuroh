"""The fetch job end to end, against the stand-in feed: each failure keeps the
last good data and its as-of time; a 304 moves the as-of time on; a good
feed merges and deletes old rows; the reads' filters filter. The service
runs with JOB_EVERY=5. Prints one line per check, and a JSON summary."""
import json
import os
import time
import urllib.request

import oracledb

SVC, STUB = "http://quakes:8080", "http://stub:9100"
DSN = os.environ["DB_DSN"]
admin = oracledb.connect(user="system", password=os.environ["ADMIN_PASSWORD"], dsn=DSN)
failures, notes = [], {}


def check(ok, what):
    print(("PASS " if ok else "FAIL ") + what, flush=True)
    if not ok:
        failures.append(what)


def q(sql, **kw):
    with admin.cursor() as cur:
        cur.execute(sql, kw)
        return cur.fetchone()


def state():
    n = q("select count(*) from svc_quakes.quakes")[0]
    checked, fetched, failures_, err = q(
        "select checked_ms, fetched_ms, failures, last_error from svc_quakes.feed_state")
    return {"rows": n, "checked": checked, "fetched": fetched, "failures": failures_, "error": err}


def hits():
    with urllib.request.urlopen(STUB + "/hits") as r:
        return json.load(r)


def mode(m):
    urllib.request.urlopen(urllib.request.Request(STUB + "/mode/" + m, method="POST")).read()


def reads(path=""):
    with urllib.request.urlopen(SVC + "/quakes" + path) as r:
        return json.load(r)


def until(pred, timeout=40):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        s = state()
        if pred(s):
            return s
        time.sleep(0.5)
    return state()


# 1. The first good fetch (the job runs at start).
s = until(lambda s: s["checked"] is not None)
check(s["rows"] == 50, f"first fetch: 50 rows (got {s['rows']})")
body = reads()
check(body.get("as_of") is not None and body.get("source_generated") is not None, "reads carry as_of and source_generated")
nulls = [x for x in body["quakes"] if "magnitude" not in x]
check(len(nulls) > 0 and all("place" not in x for x in nulls), f"null magnitudes and places are absent, not null ({len(nulls)} quakes)")
h = hits()
check(h["last_ua"] == "namuroh-quakewatch/0.1 (+https://namuroh.com)", f"user agent {h['last_ua']!r}")

# 2. Filters.
m = reads("?min_magnitude=4.5")["quakes"]
check(all(x["magnitude"] >= 4.5 for x in m), f"min_magnitude=4.5: {len(m)} quakes, all >= 4.5")
box = reads("?min_latitude=30&max_latitude=45&min_longitude=-130&max_longitude=-110")["quakes"]
check(all(30 <= x["latitude"] <= 45 and -130 <= x["longitude"] <= -110 for x in box), f"a box: {len(box)} quakes, all inside")
anti = reads("?min_longitude=170&max_longitude=-170")["quakes"]
check(all(x["longitude"] >= 170 or x["longitude"] <= -170 for x in anti), f"across the antimeridian: {len(anti)} quakes")
check(len(reads("?limit=3")["quakes"]) == 3, "limit=3")
times = [x["time"] for x in reads()["quakes"]]
check(times == sorted(times, reverse=True), "newest first")

# 3. Failures keep the last good data and its as-of time.
for m_, label, extra in [("500", "500 every time", 3), ("html", "a maintenance page", 1),
                         ("broken", "a latitude of 200", 1), ("429", "429, Retry-After 1", 3)]:
    before, h0 = state(), hits().get(m_, 0)
    mode(m_)
    s = until(lambda s: s["failures"] > before["failures"], timeout=60)
    served = hits().get(m_, 0) - h0
    check(s["rows"] == before["rows"] and s["checked"] == before["checked"],
          f"{label}: {served} requests for {s['failures'] - before['failures']} run(s); rows {s['rows']}, as_of unchanged; error {s['error']!r}")
    check(served in (extra, 2 * extra), f"{label}: {extra} attempt(s) per run")
    mode("good")
    until(lambda s: s["failures"] == 0)

# 4. A 304 moves as_of on and changes nothing else.
before = state()
mode("304")
s = until(lambda s: s["checked"] > before["checked"])
check(s["rows"] == before["rows"] and s["fetched"] == before["fetched"], "304: as_of moved on, the rows and the last fetch didn't")
h = hits()
check(h["last_ims"] is not None, f"If-Modified-Since sent: {h['last_ims']!r}")

# 5. 500 features merged, and a row older than 30 days deleted.
with oracledb.connect(user="svc_quakes", password=os.environ["OWNER_PASSWORD"], dsn=DSN) as c, c.cursor() as cur:
    cur.execute("insert into quakes (id, time_ms, updated_ms, lon, lat, depth_km, url) values "
                "('old1', :t, :t, 0, 0, 0, 'https://example.test')", t=int(time.time() * 1000) - 40 * 86_400_000)
    c.commit()
before = state()
mode("big")
s = until(lambda s: s["rows"] >= 500 and s["fetched"] > before["fetched"])
check(s["rows"] == 550, f"500 features merged beside the first 50, the old row deleted: {s['rows']} rows")
check(q("select count(*) from svc_quakes.quakes where id = 'old1'")[0] == 0, "the 40-day-old row is gone")
before = state()
s = until(lambda s: s["fetched"] > before["fetched"])
check(s["rows"] == 550, "a second big fetch: the same 550 rows, updated in place")
mode("good")
print(json.dumps({"failures": failures}))
