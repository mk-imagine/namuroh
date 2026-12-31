"""A service's own probe, apart from its API, as quake watch's
(services/quakes/src/liveness.rs): a second listener on the container's
loopback alone, so nothing through the gateway reaches it, and it logs
nothing. GET / answers 200 while the API listens, 503 otherwise; a service
may add a path that answers a line, or 503 while it has none. It touches no
database: a probe holds no session. Standard library only, on a thread."""

import http.client
import threading
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

ADDRESS = ("127.0.0.1", 8081)


type Line = Callable[[], str | None]


def start(up: Callable[[], bool], address: tuple[str, int] = ADDRESS,
          lines: Mapping[str, Line] | None = None) -> ThreadingHTTPServer:
    """Serves the probe on a daemon thread; up() says whether the API
    listens, and `lines` has the other paths."""
    answers: dict[str, Line] = {**(lines or {}), "/": lambda: "ok" if up() else None}

    class Probe(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            line = answers[self.path]() if self.path in answers else None
            body = f"{line or 'not known'}\n".encode()
            self.send_response(503 if line is None else 200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    class Server(ThreadingHTTPServer):
        def handle_error(self, request: object, client_address: object) -> None:
            pass   # a probe that hung up early: nothing to log

    server = Server(address, Probe)
    threading.Thread(target=server.serve_forever, name="liveness", daemon=True).start()
    return server


def ask(path: str, address: tuple[str, int] = ADDRESS) -> str | None:
    """A path's line, for a command run beside the service; None without one."""
    conn = http.client.HTTPConnection(*address, timeout=3)
    try:
        conn.request("GET", path)
        answer = conn.getresponse()
        text = answer.read().decode()
        return text.rstrip("\n") if answer.status == 200 else None
    except (OSError, http.client.HTTPException):
        return None
    finally:
        conn.close()
