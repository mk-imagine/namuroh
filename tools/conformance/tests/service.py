"""A stand-in service for the suite's own tests (#201): it answers fixture/'s
contract, so the suite can be run whole against a service that is right, and
against one with a fault a real service might have. Its rules are written out
here, not read from the contract, or a mistake in how the suite reads one
would be in both.

It checks paths and queries only: not a token, a body or a condition, whose
checks have services of their own to fail (README.md, "Mutation checks"). It
keeps the address of every request, for what each carried."""

import json
import re
import threading
from contextlib import contextmanager
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

# What a faulty service gets wrong. Each is one rule of /games/{name}/value,
# or, for the first, of every operation with a required parameter.
FAULTS = {
    "a missing required parameter ignored",
    "the order ignored",
    "the order checked only between values sent",   # not against a default
    "an equal value refused",                       # < for <=
    "a date checked by its pattern alone",
    "a date cut from a date and time",
    "a date with any separator",
    "an enum ignored",
    "an enum read in any case",
}


def number(text):
    def refuse(name):
        raise ValueError(name)
    value = json.loads(text, parse_constant=refuse)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or text != text.strip():
        raise ValueError(text)
    return value


def integer(text):
    value = number(text)
    if value != int(value):
        raise ValueError(text)
    return int(value)


def between(read, low, high):
    def check(text):
        value = read(text)
        if not low <= value <= high:
            raise ValueError(text)
        return value
    return check


def name(text):
    if not re.fullmatch(r"[a-z0-9-]{1,32}", text):
        raise ValueError(text)
    return text


def rules(template, faults):
    """The operation's query parameters, each with the function that reads it."""
    def day(text):
        if "a date cut from a date and time" in faults:
            text = text[:10]
        if "a date with any separator" in faults:
            text = text.replace("/", "-")
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
            raise ValueError(text)
        return text if "a date checked by its pattern alone" in faults else date.fromisoformat(text)

    def filing(text):
        if "an enum read in any case" in faults:
            text = text.lower()
        if text not in ("single", "joint") and "an enum ignored" not in faults:
            raise ValueError(text)
        return text

    return {
        "/things": {"limit": between(integer, 1, 50), "max_weight": between(number, 0, 100), "after": name},
        "/games/{name}/value": {
            "jackpot": between(integer, 1_000_000, 10_000_000_000), "cash": between(integer, 1, 10_000_000_000),
            "min_share": between(number, 0, 100), "max_share": between(number, 0, 100), "on": day, "filing": filing},
        "/plays/{name}": {"year": between(integer, 2000, 2100)},
    }.get(template, {})


REQUIRED = {"/games/{name}/value": "jackpot", "/plays/{name}": "year"}
DEFAULTS = {"min_share": 20, "max_share": 50}


def status(template, path_name, query, faults):
    """What the path and the query get: 200, 400 or 404."""
    try:
        if path_name is not None:
            name(path_name)
        values = {}
        for key, read in rules(template, faults).items():
            if len(query.get(key, [])) > 1:
                raise ValueError(f"{key} given twice")
            if key in query:
                values[key] = read(query[key][0])
        if REQUIRED.get(template, "") not in ("", *values) and "a missing required parameter ignored" not in faults:
            raise ValueError("a required parameter is missing")
        if template == "/games/{name}/value" and "the order ignored" not in faults:
            if "the order checked only between values sent" not in faults:
                values = {**DEFAULTS, **values}
            for low, high in (("cash", "jackpot"), ("min_share", "max_share")):
                if low in values and high in values:
                    a, b = values[low], values[high]
                    if a > b or (a == b and "an equal value refused" in faults):
                        raise ValueError(f"{low} over {high}")
    except ValueError:
        return 400
    return 404 if path_name is not None and path_name.startswith("conformance-absent") else 200


class Handler(BaseHTTPRequestHandler):
    def answer(self):
        self.server.requests.append(f"{self.command} {self.path}")
        self.read_body()
        address = urlsplit(self.path)
        first, *rest = [unquote(part) for part in address.path.split("/")[1:]]
        template = "/".join(["", first, *(["{name}"] if rest else []), *rest[1:]])
        code = status(template, rest[0] if rest else None, parse_qs(address.query, keep_blank_values=True),
                      self.server.faults)
        body = {"things": []} if code == 200 else {"error": "refused"}
        if code == 200 and self.command != "GET":
            code, body = 204 if template == "/plays/{name}" else 201, None
        self.send_response(code)
        self.send_header("ETag", '"1"')
        if body is not None:
            self.send_header("Content-Type", "application/json")
        self.end_headers()
        if body is not None:
            self.wfile.write(json.dumps(body).encode())

    do_GET = do_PUT = do_DELETE = answer

    def read_body(self):
        """Reads it all, whole or chunked: closing on unread bytes resets the
        connection under the suite."""
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.headers.get("Transfer-Encoding") == "chunked":
            while size := int(self.rfile.readline(), 16):
                self.rfile.read(size + 2)
            self.rfile.readline()

    def log_message(self, fmt, *args):
        pass


@contextmanager
def serve(*faults):
    """The service, with the faults named, listening: a server with its
    address in .url and, in .requests, each request's method and address."""
    assert set(faults) <= FAULTS, faults
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.faults, server.requests = faults, []
    server.url = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
