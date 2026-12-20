"""The key cache (pyspike/token.py) against ADR 0007's item 9, offline: a
local key server that counts fetches, as the TypeScript and Rust spikes
checked theirs. Exits 1 on any failure.

  docker run --rm --network none <check image> /app/check/keys.py"""

import base64
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from pyspike import token

ISS, AUD, GROUP = "https://issuer.test/realms/namuroh", "pyspike", "pyspike"
UID = "6f1f8e3c-0d7a-4a43-9a4f-2b9a0c1d2e3f"


def b64(n: int) -> str:
    return base64.urlsafe_b64encode(n.to_bytes((n.bit_length() + 7) // 8, "big")).rstrip(b"=").decode()


class Issuer:
    def __init__(self):
        self.keys, self.fetches, self.delay, self.down = {}, 0, 0.0, False
        issuer = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                issuer.fetches += 1
                if issuer.down:
                    self.send_response(503)
                    self.end_headers()
                    return
                time.sleep(issuer.delay)
                body = json.dumps({"keys": [
                    {"kty": "RSA", "use": "sig", "alg": "RS256", "kid": kid, "n": b64(k.public_key().public_numbers().n),
                     "e": b64(k.public_key().public_numbers().e)} for kid, k in issuer.keys.items()]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/keys"

    def add(self, kid):
        self.keys[kid] = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def sign(self, kid, **claims):
        now = int(time.time())
        payload = {"iss": ISS, "aud": AUD, "exp": now + 300, "iat": now, "namuroh_uid": UID, "groups": [GROUP], **claims}
        return jwt.encode(payload, self.keys[kid], algorithm="RS256", headers={"kid": kid})


failed = []


def expect(name, ok, detail=""):
    print(("ok    " if ok else "FAIL  ") + name + (f" ({detail})" if detail else ""))
    if not ok:
        failed.append(name)


def fresh():
    issuer = Issuer()
    issuer.add("k1")
    keys = token.Keys(issuer.url)
    keys._fetch_logged("start")
    return issuer, keys, token.Checker(keys, ISS, AUD, GROUP)


def attempt(checker, tok):
    t = time.monotonic()
    try:
        return checker.check("Bearer " + tok), time.monotonic() - t
    except token.Refused as r:
        return r.status, time.monotonic() - t


def main():
    issuer, keys, checker = fresh()
    got, _ = attempt(checker, issuer.sign("k1"))
    expect("a token under the known key is accepted", got == UID, f"{issuer.fetches} fetch")

    issuer.add("k2")
    before = issuer.fetches
    got, took = attempt(checker, issuer.sign("k2"))
    expect("a key published just after the start's fetch is accepted at once",
           got == UID and issuer.fetches == before + 1, f"{took * 1000:.0f} ms, {issuer.fetches - before} fetch")

    issuer, keys, checker = fresh()
    before = issuer.fetches
    for i in range(50):
        attempt(checker, jwt.encode({"iss": ISS}, "x" * 32, algorithm="HS256", headers={"kid": f"junk{i}"}))
    expect("50 unknown key IDs within a minute make 1 fetch", issuer.fetches - before == 1,
           f"{issuer.fetches - before} fetches")

    issuer, keys, checker = fresh()
    issuer.down = True
    before = issuer.fetches
    results = [attempt(checker, issuer.sign("k1"))[0] for _ in range(5)]
    expect("the issuer down: known keys still accepted, no fetch per request",
           results == [UID] * 5 and issuer.fetches == before, f"{issuer.fetches - before} fetches")
    keys._fetch_logged("timer")
    got, _ = attempt(checker, issuer.sign("k1"))
    expect("a failed timer fetch keeps the old keys", got == UID)

    issuer, keys, checker = fresh()
    issuer.add("k3")
    issuer.delay = 5.0
    got, took = attempt(checker, issuer.sign("k3"))
    expect("the issuer slow (5 s): the request refused within about 2 s", got == 401 and 1.9 < took < 2.6,
           f"{took:.2f} s")
    issuer.add("k4")
    got, took = attempt(checker, issuer.sign("k4"))
    expect("the next unknown key ID within the minute refused at once", got == 401 and took < 0.1,
           f"{took * 1000:.1f} ms")

    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
