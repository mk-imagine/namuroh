"""Local only: a stand-in for USGS's day feed (2.5_day.geojson), so the local
stack, CI and the tests never call USGS (ADR 0021). compose.yaml's
`quakes-feed` runs it in the migrate image, never in a release:
deploy/release/compose.yaml has no such service, and names USGS's address.

GET /earthquakes/feed/v1.0/summary/2.5_day.geojson, USGS's own path, answers
the saved sample (services/quakes/testdata, mounted at /data) with every time
moved on so the newest quake is about now, regenerated once a minute as USGS's
is: within a minute the body is the same, Last-Modified is the minute, and
If-Modified-Since at or after it gets 304. Anything else is 404. It logs
nothing per request.
"""
import email.utils
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SAMPLE = json.load(open("/data/2.5_day.sample.json"))
GENERATED = SAMPLE["metadata"]["generated"]
PATH = "/earthquakes/feed/v1.0/summary/2.5_day.geojson"


def feed(minute_ms: int) -> bytes:
    shift = minute_ms - GENERATED
    d = json.loads(json.dumps(SAMPLE))
    d["metadata"]["generated"] = minute_ms
    for f in d["features"]:
        f["properties"]["time"] += shift
        f["properties"]["updated"] += shift
    return json.dumps(d).encode()


class Feed(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != PATH:
            return self.answer(404, b"not found\n", "text/plain")
        minute = int(time.time()) // 60 * 60
        since = self.headers.get("If-Modified-Since")
        if since:
            try:
                if email.utils.parsedate_to_datetime(since).timestamp() >= minute:
                    return self.answer(304, b"", None, minute)
            except (TypeError, ValueError):
                pass
        self.answer(200, feed(minute * 1000), "application/json", minute)

    def answer(self, status, body, ctype, minute=None):
        self.send_response(status)
        if ctype:
            self.send_header("Content-Type", ctype)
        if minute is not None:
            self.send_header("Last-Modified", email.utils.formatdate(minute, usegmt=True))
            self.send_header("Cache-Control", "public, max-age=60")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("0.0.0.0", 9100), Feed).serve_forever()
