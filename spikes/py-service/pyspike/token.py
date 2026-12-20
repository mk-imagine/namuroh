"""ADR 0007's token check, with PyJWT for the signature and claims and a key
cache of our own, as ADR 0007 says for Python: PyJWT's PyJWKClient refetches
on every unknown key ID, with no limit.

The cache (item 9), as the TypeScript and Rust services hold theirs:
- fetched at start, then every 15 minutes on a timer of its own, keeping the
  old keys when a fetch fails;
- on an unknown key ID, a refresh at most once a minute, counted apart from
  the timer's, and a request waits for it at most 2 s.

A request learns the user from here: check() returns the token's namuroh_uid
(item 6) once every check has passed, and nothing else of the token."""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.request

import jwt

from . import log

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
REFRESH_EVERY = 15 * 60
UNKNOWN_EVERY = 60
WAIT = 2.0
LEEWAY = 5


class Refused(Exception):
    """A request the token check refuses: 401 or 403, and why, for the log
    and the error body. Never holds the token."""

    def __init__(self, status: int, why: str):
        super().__init__(why)
        self.status = status
        self.why = why


class Keys:
    def __init__(self, url: str):
        self.url = url
        self.keys: dict[str, object] = {}
        self.lock = threading.Lock()
        self.last_unknown = -UNKNOWN_EVERY   # time.monotonic() of the last unknown-ID refresh
        self.pending: threading.Event | None = None   # an unknown-ID refresh in flight

    def fetch(self) -> None:
        """One fetch; the keys are replaced only by a good answer."""
        with urllib.request.urlopen(self.url, timeout=WAIT) as r:
            data = json.load(r)
        keys = {k["kid"]: jwt.PyJWK(k, algorithm="RS256").key
                for k in data.get("keys", [])
                if k.get("kty") == "RSA" and k.get("use", "sig") == "sig" and isinstance(k.get("kid"), str)}
        with self.lock:
            self.keys = keys

    def _fetch_logged(self, why: str) -> None:
        try:
            self.fetch()
        except Exception as e:   # the old keys stay; the next refresh may work
            log.warn("token keys not refreshed", why=why, error=type(e).__name__)

    def start(self) -> None:
        """The first fetch, then the timer, on a daemon thread."""
        self._fetch_logged("start")

        def timer():
            while True:
                time.sleep(REFRESH_EVERY)
                self._fetch_logged("timer")
        threading.Thread(target=timer, name="token-keys", daemon=True).start()

    def known(self, kid: str):
        with self.lock:
            return self.keys.get(kid)

    def get(self, kid: str):
        """The key for kid, refreshing for an unknown one at most once a minute,
        waiting at most WAIT seconds. Blocking: an async caller runs it in a thread."""
        key = self.known(kid)
        if key is not None:
            return key
        with self.lock:
            now = time.monotonic()
            if self.pending is None:
                if now - self.last_unknown < UNKNOWN_EVERY:
                    return None
                self.last_unknown = now
                self.pending = threading.Event()
                event, run = self.pending, True
            else:
                event, run = self.pending, False
        if run:
            def refresh():
                self._fetch_logged("unknown key ID")
                with self.lock:
                    self.pending = None
                event.set()
            threading.Thread(target=refresh, daemon=True).start()
        event.wait(WAIT)
        return self.known(kid)


class Checker:
    def __init__(self, keys: Keys, issuer: str, audience: str, group: str):
        self.keys, self.issuer, self.audience, self.group = keys, issuer, audience, group

    def header_kid(self, authorization: str | None) -> tuple[str, str]:
        """Item 1: the bearer token and its key ID, before any key is needed."""
        if not authorization:
            raise Refused(401, "no token")
        scheme, _, raw = authorization.partition(" ")
        if scheme.lower() != "bearer" or not raw.strip():
            raise Refused(401, "not a bearer token")
        raw = raw.strip()
        try:
            header = jwt.get_unverified_header(raw)
        except jwt.PyJWTError as e:
            raise Refused(401, f"malformed token: {type(e).__name__}") from None
        kid = header.get("kid")
        if not isinstance(kid, str):
            raise Refused(401, "no key ID")
        return raw, kid

    def verify(self, raw: str, key) -> str:
        """Items 2 to 7, given the key; the user's namuroh_uid."""
        if key is None:
            raise Refused(401, "unknown signing key")
        try:
            claims = jwt.decode(raw, key, algorithms=["RS256"], audience=self.audience, issuer=self.issuer,
                                leeway=LEEWAY, options={"require": ["exp", "iss", "aud"]})
        except jwt.PyJWTError as e:
            raise Refused(401, f"{type(e).__name__}: {e}") from None
        uid = claims.get("namuroh_uid")
        if not isinstance(uid, str) or not UUID.match(uid):
            raise Refused(401, "no namuroh_uid, or not a lowercase UUID")
        groups = claims.get("groups")
        if not isinstance(groups, list) or self.group not in groups:
            raise Refused(403, "not in the service's group")
        return uid

    def check(self, authorization: str | None) -> str:
        """The whole check, blocking (the threaded server's)."""
        raw, kid = self.header_kid(authorization)
        return self.verify(raw, self.keys.get(kid))
