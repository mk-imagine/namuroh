"""S3 hello service in Python (service B). Throwaway.

It trusts nothing from the gateway: every request needs a bearer token that
passes the per-service checklist in check(), against the issuer's published
keys. Standard library HTTP server, PyJWT for the token.
"""
import json
import os
import re
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jwt

NAME = os.environ["SERVICE_NAME"]
ISSUER = os.environ["ISSUER"]
JWKS_URL = os.environ["JWKS_URL"]
AUDIENCE = os.environ["AUDIENCE"]
GROUP = os.environ["REQUIRED_GROUP"]
LEEWAY = int(os.environ.get("LEEWAY_SECONDS", "5"))
REFRESH_EVERY = int(os.environ.get("JWKS_REFRESH_SECONDS", "900"))
MIN_REFRESH = int(os.environ.get("JWKS_MIN_REFRESH_SECONDS", "60"))
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class Keys:
    """The issuer's signing keys by key ID.

    Refreshed every REFRESH_EVERY seconds, and on an unknown key ID at most
    once per MIN_REFRESH seconds, so junk key IDs can't flood the issuer.
    The two are counted apart, as Go's keyfunc does: a routine fetch must not
    use up the allowance a key rotation needs. PyJWT's own PyJWKClient
    refetches on every unknown key ID.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.keys = {}
        self.fetched = None  # time.monotonic() of the last fetch, for any reason
        self.unknown = None  # time.monotonic() of the last fetch for an unknown key ID

    def _fetch(self):
        with urllib.request.urlopen(JWKS_URL, timeout=5) as r:
            data = json.load(r)
        self.keys = {k["kid"]: jwt.PyJWK(k, algorithm="RS256").key
                     for k in data.get("keys", [])
                     if k.get("kty") == "RSA" and k.get("use", "sig") == "sig" and "kid" in k}

    def get(self, kid):
        with self.lock:
            now = time.monotonic()
            due = self.fetched is None or now - self.fetched >= REFRESH_EVERY
            missing = kid not in self.keys and (self.unknown is None or now - self.unknown >= MIN_REFRESH)
            if due or missing:
                self.fetched = now
                if missing and not due:
                    self.unknown = now
                try:
                    self._fetch()
                except Exception as e:  # keep the old keys; the next refresh may work
                    print(f"refreshing keys: {e}", flush=True)
            return self.keys.get(kid)


KEYS = Keys()


def check(authorization):
    """RS256 only, this issuer, this audience, an expiry; then namuroh_uid and the group."""
    if not authorization.startswith("Bearer "):
        return 401, {"error": "no bearer token"}
    raw = authorization[len("Bearer "):]
    try:
        key = KEYS.get(jwt.get_unverified_header(raw).get("kid"))
        if key is None:
            return 401, {"error": "unknown signing key"}
        c = jwt.decode(raw, key, algorithms=["RS256"], audience=AUDIENCE, issuer=ISSUER,
                       leeway=LEEWAY, options={"require": ["exp", "iss", "aud"]})
    except jwt.PyJWTError as e:
        return 401, {"error": f"{type(e).__name__}: {e}"}
    uid = c.get("namuroh_uid")
    if not isinstance(uid, str) or not UUID.match(uid):
        return 401, {"error": "no namuroh_uid"}
    groups = c.get("groups") or []
    if GROUP not in groups:
        return 403, {"error": f"not in group {GROUP}"}
    aud = c["aud"] if isinstance(c["aud"], list) else [c["aud"]]
    return 200, {"service": NAME, "namuroh_uid": uid, "groups": groups, "aud": aud}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/healthz":
            status, body = 200, {"status": "ok"}
        else:
            status, body = check(self.headers.get("Authorization", ""))
            if status == 200:
                body["path"] = self.path
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    print(f"{NAME} listening on :8000 (issuer {ISSUER}, audience {AUDIENCE}, group {GROUP})", flush=True)
    ThreadingHTTPServer(("", 8000), Handler).serve_forever()
