"""The service's own probe, apart from its API, as quake watch's
(services/quakes/src/liveness.rs): a second listener on the container's
loopback alone, so nothing through the gateway reaches it, and it logs
nothing. GET / answers 200 while the API listens, 503 otherwise. It touches
no database: a probe holds no session. Standard library only, on a thread,
for either candidate."""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ADDR = ("127.0.0.1", 8081)


def start(up) -> ThreadingHTTPServer:
    """Serves the probe on a daemon thread; up() says whether the API listens."""

    class Probe(BaseHTTPRequestHandler):
        def do_GET(self):
            ok = self.path == "/" and up()
            body = b"ok\n" if ok else b"not listening\n"
            self.send_response(200 if ok else 503)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    class Server(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            pass   # a probe that hung up early: nothing to log

    server = Server(ADDR, Probe)
    threading.Thread(target=server.serve_forever, name="liveness", daemon=True).start()
    return server
