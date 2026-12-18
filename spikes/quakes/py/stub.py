"""A stand-in for USGS's feed, so failures are tried here and never there.
GET /feed answers by the current mode; POST /mode/<name> sets it.
  good     the saved 2.5_day sample, new ids each call (a new feed)
  big      500 features, from the sample, as a batch upsert's test
  304      304 Not Modified
  500      500 every time;  429  429 with Retry-After: 1
  slow     waits 120 s (the client's 30 s timeout ends it)
  html     200 with a maintenance page;  broken  200 with a latitude of 200
GET /hits gives the count of each mode served."""
import copy
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SAMPLE = json.load(open("/data/2.5_day.sample.json"))
state = {"mode": "good", "hits": {}, "n": 0}
lock = threading.Lock()


def feed(n_features, generation):
    d = copy.deepcopy(SAMPLE)
    base = d["features"]
    now = int(time.time() * 1000)
    feats = []
    for i in range(n_features):
        f = copy.deepcopy(base[i % len(base)])
        f["id"] = f"{f['id']}x{i}" if n_features > len(base) else f["id"]
        f["properties"]["time"] = now - i * 60_000
        f["properties"]["updated"] = now + generation  # changed each call
        if i % 7 == 0:
            f["properties"]["mag"] = None   # USGS sends null magnitudes now and then
            f["properties"]["place"] = None
        feats.append(f)
    d["features"] = feats
    d["metadata"]["count"] = len(feats)
    d["metadata"]["generated"] = now
    return json.dumps(d).encode()


class H(BaseHTTPRequestHandler):
    def send(self, status, body=b"", headers=()):
        self.send_response(status)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        with lock:
            state["mode"] = self.path.rsplit("/", 1)[-1]
        self.send(204)

    def do_GET(self):
        if self.path == "/hits":
            return self.send(200, json.dumps({**state["hits"], "mode": state["mode"],
                                              "last_ua": state.get("ua"), "last_ims": state.get("ims")}).encode())
        with lock:
            mode = state["mode"]
            state["hits"][mode] = state["hits"].get(mode, 0) + 1
            state["n"] += 1
            n = state["n"]
            state["ua"] = self.headers.get("User-Agent")
            state["ims"] = self.headers.get("If-Modified-Since")
        lm = [("Last-Modified", time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime())),
              ("Content-Type", "application/json")]
        if mode == "good":
            return self.send(200, feed(len(SAMPLE["features"]), n), lm)
        if mode == "big":
            return self.send(200, feed(500, n), lm)
        if mode == "304":
            return self.send(304)
        if mode == "500":
            return self.send(500, b"oops")
        if mode == "429":
            return self.send(429, b"slow down", [("Retry-After", "1")])
        if mode == "slow":
            time.sleep(120)
            return self.send(200, feed(5, n), lm)
        if mode == "html":
            return self.send(200, b"<html>maintenance</html>", [("Content-Type", "text/html")])
        if mode == "broken":
            d = json.loads(feed(len(SAMPLE["features"]), n))
            d["features"][3]["geometry"]["coordinates"][1] = 200
            return self.send(200, json.dumps(d).encode(), lm)
        self.send(404)

    def log_message(self, *a):
        pass


ThreadingHTTPServer(("0.0.0.0", 9100), H).serve_forever()
