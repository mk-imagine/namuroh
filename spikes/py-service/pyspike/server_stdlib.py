"""Candidate A: Python's own http.server (ThreadingHTTPServer), no web
framework: a thread per connection, the sync pool, the token check called by
each signed-in route.

What http.server leaves to the service, all written here:
- request bodies sent chunked, which is how the gateway forwards every write
  (reqwest's wrap_stream, services/gateway/src/web.rs): http.server reads
  only Content-Length, so without read_body() a write through the gateway
  arrives empty;
- a body cap, HEAD, the listen backlog (5 by default), a socket timeout, and
  the access log on stderr in plain text (silenced);
- the answer in one buffered send, with TCP_NODELAY (Handler).

Python's documentation: "http.server is not recommended for production. It
only implements basic security checks." Here only the gateway calls it."""

from __future__ import annotations

import re
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

import msgspec

from . import check, db, liveness, log, token
from .config import Config, ConfigError

CHUNK_SIZE = re.compile(rb"[0-9A-Fa-f]{1,8}")


class Server(ThreadingHTTPServer):
    request_queue_size = 128
    daemon_threads = True


def encode(body) -> bytes:
    return msgspec.json.encode(body)


class App:
    def __init__(self, cfg: Config, keys: token.Keys):
        self.cfg = cfg
        self.contract = check.Contract(cfg.skip_schema_check)
        self.checker = token.Checker(keys, cfg.issuer, cfg.audience, cfg.group)
        self.pool = db.Pool(cfg)

    def handle(self, h: "Handler") -> None:
        path, _, query = h.path.partition("?")
        headers: dict[str, str] = {}
        try:
            status, body = self.route(h, path, query)
        except check.BadRequest as e:
            status, body = 400, {"error": e.why}
        except token.Refused as r:
            log.info("refused", status=r.status, why=r.why)
            status, body = r.status, {"error": "unauthorized" if r.status == 401 else "forbidden"}
        except db.Unavailable:
            status, body = 503, {"error": "the database is unavailable"}
        except Exception as e:
            log.error("request failed", error=type(e).__name__, detail=str(e)[:200])
            status, body = 500, {"error": "internal error"}
        if status == 401:
            headers["WWW-Authenticate"] = "Bearer"
        if not h.body_read and (h.headers.get("Content-Length", "0") != "0" or h.headers.get("Transfer-Encoding")):
            h.close_connection = True   # an unread body would be read as the next request
        data = encode(body)
        h.send_response(status)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(data)))
        for k, v in headers.items():
            h.send_header(k, v)
        if h.close_connection:
            h.send_header("Connection", "close")
        h.end_headers()
        if h.command != "HEAD":
            h.wfile.write(data)

    def route(self, h: "Handler", path: str, query: str):
        method = "GET" if h.command == "HEAD" else h.command
        parts = path.split("/")
        if method == "GET" and path == "/games":
            q = self.contract.query("GameQuery", query)
            limit = 50 if q.limit is msgspec.UNSET else q.limit
            max_price = None if q.max_price is msgspec.UNSET else q.max_price
            return 200, {"games": self.pool.games(limit, max_price)}
        if method == "GET" and len(parts) == 3 and parts[1] == "games" and parts[2]:
            try:
                text = unquote(parts[2], errors="strict")
            except UnicodeDecodeError:
                raise check.BadRequest("the ID isn't UTF-8") from None
            game = self.pool.game(self.contract.param("GameId", text))
            return (200, game) if game else (404, {"error": "no such game"})
        if path == "/picks" and method in ("GET", "POST"):
            # How a request learns the user: the token's namuroh_uid, once
            # every ADR 0007 check has passed.
            uid = self.checker.check(h.headers.get("Authorization"))
            if method == "GET":
                return 200, {"picks": self.pool.picks(uid)}
            new = self.contract.body("NewPick", h.read_body())
            return 201, self.pool.save(uid, new)
        raise token.Refused(401, "no such route")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "pyspike"
    sys_version = ""
    timeout = 30          # a stalled client frees its thread
    # By default http.server writes the headers and the body as two sends,
    # unbuffered, with Nagle's algorithm on: the body then waits for the
    # client's delayed ACK, about 40 ms on every answer (README, "Memory and
    # a short load"). Buffered, an answer goes in one send at the end of the
    # request; with TCP_NODELAY, one larger than the buffer isn't held back.
    wbufsize = -1
    disable_nagle_algorithm = True
    app: App

    def setup(self):
        super().setup()
        self.body_read = False

    def read_body(self) -> bytes:
        """The request's body, chunked or by Content-Length, at most MAX_BODY."""
        self.body_read = True
        cap = check.MAX_BODY
        te = self.headers.get("Transfer-Encoding")
        if te is not None:
            if te.strip().lower() != "chunked":
                self.close_connection = True
                raise check.BadRequest("unsupported transfer encoding")
            out = bytearray()
            while True:
                line = self.rfile.readline(1024).split(b";", 1)[0].strip()
                if not CHUNK_SIZE.fullmatch(line):
                    self.close_connection = True
                    raise check.BadRequest("a malformed chunk")
                size = int(line, 16)
                if size == 0:
                    while self.rfile.readline(1024) not in (b"\r\n", b"\n", b""):
                        pass   # trailers, ignored
                    return bytes(out)
                if len(out) + size > cap:
                    self.close_connection = True
                    raise check.BadRequest(f"the body is over {cap} bytes")
                out += self.rfile.read(size)
                if self.rfile.readline(3) not in (b"\r\n", b"\n"):
                    self.close_connection = True
                    raise check.BadRequest("a malformed chunk")
        n = self.headers.get("Content-Length")
        if n is None:
            return b""
        if not n.isdigit():
            self.close_connection = True
            raise check.BadRequest("a malformed Content-Length")
        if int(n) > cap:
            self.close_connection = True
            raise check.BadRequest(f"the body is over {cap} bytes")
        return self.rfile.read(int(n))

    def _any(self):
        self.app.handle(self)

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _any

    def log_message(self, format, *args):
        pass   # no access log; the app logs refusals and failures


def main() -> None:
    try:
        cfg = Config.load()
    except ConfigError as e:
        log.error("configuration", error=str(e))
        sys.exit(2)
    keys = token.Keys(cfg.keys_url)
    keys.start()
    Handler.app = App(cfg, keys)
    server = Server(("0.0.0.0", 8080), Handler)
    up = threading.Event()
    liveness.start(up.is_set)
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown).start())
    up.set()
    log.info("listening", port=8080, server="stdlib", pool_max=cfg.pool_max,
             idle_timeout=cfg.idle_timeout, skip_schema_check=cfg.skip_schema_check)
    server.serve_forever()
    up.clear()
    Handler.app.pool.close()
    log.info("stopped")


if __name__ == "__main__":
    main()
