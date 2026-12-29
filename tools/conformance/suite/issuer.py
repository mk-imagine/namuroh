"""A stand-in token issuer for the conformance suite (#37).

`python issuer.py serve` publishes, as a JWK set at /keys, the public half of
every key in KEYS_DIR (one PEM per key ID, named <kid>.pem). It creates the
first key, k1, if there is none, so the service under test finds it at its
start. The suite adds keys to KEYS_DIR to test a rotation; each request
re-reads the folder, so a new key is published at once.

The rest of this module is what the tests use to sign and forge tokens.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sys
import time
import uuid
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

KEYS_DIR = Path(os.environ.get("KEYS_DIR", "/keys"))
PORT = int(os.environ.get("ISSUER_PORT", "9000"))


def new_key(kid: str, folder: Path = KEYS_DIR) -> rsa.RSAPrivateKey:
    """Creates a key and writes it as <kid>.pem, atomically, so a reader never sees half a file."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    tmp = folder / f".{kid}.tmp"
    tmp.write_bytes(pem)
    tmp.rename(folder / f"{kid}.pem")
    return key


@lru_cache
def load_key(kid: str, folder: Path = KEYS_DIR) -> rsa.RSAPrivateKey:
    """A key by its ID, read once: it never changes, and reading it checks it,
    which takes far longer than signing a token."""
    return serialization.load_pem_private_key((folder / f"{kid}.pem").read_bytes(), password=None)


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def jwk(kid: str, key: rsa.RSAPrivateKey) -> dict:
    """The public key as a JWK, with "alg" as Keycloak publishes it."""
    n = key.public_key().public_numbers()
    return {"kty": "RSA", "kid": kid, "use": "sig", "alg": "RS256",
            "n": b64url(n.n.to_bytes((n.n.bit_length() + 7) // 8, "big")),
            "e": b64url(n.e.to_bytes((n.e.bit_length() + 7) // 8, "big"))}


def jwk_set(folder: Path = KEYS_DIR) -> dict:
    return {"keys": [jwk(p.stem, load_key(p.stem, folder)) for p in sorted(folder.glob("*.pem"))]}


# --- Tokens -----------------------------------------------------------------

def claims(issuer: str, audience, group: str, **changes) -> dict:
    """A valid token's claims for a new user, with any claim changed or, as None, removed."""
    now = int(time.time())
    out = {"iss": issuer, "aud": audience, "exp": now + 120, "iat": now,
           "namuroh_uid": str(uuid.uuid4()), "groups": [group]}
    for name, value in changes.items():
        if value is None:
            out.pop(name, None)
        else:
            out[name] = value
    return out


def sign(payload: dict, kid: str, key: rsa.RSAPrivateKey | None = None) -> str:
    return jwt.encode(payload, key or load_key(kid), algorithm="RS256", headers={"kid": kid})


def unsigned(payload: dict, kid: str) -> str:
    """alg: none, with an empty signature."""
    head = b64url(json.dumps({"alg": "none", "typ": "JWT", "kid": kid}).encode())
    return f"{head}.{b64url(json.dumps(payload).encode())}."


def hs256_with_public_key(payload: dict, kid: str) -> str:
    """HS256, keyed with the issuer's public key: the classic algorithm confusion."""
    pub = load_key(kid).public_key().public_bytes(serialization.Encoding.PEM,
                                                  serialization.PublicFormat.SubjectPublicKeyInfo)
    head = b64url(json.dumps({"alg": "HS256", "typ": "JWT", "kid": kid}).encode())
    body = b64url(json.dumps(payload).encode())
    sig = hmac.new(pub, f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{b64url(sig)}"


def changed_payload(token: str, **changes) -> str:
    """A valid token with its payload changed and its signature kept."""
    head, body, sig = token.split(".")
    payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    payload.update(changes)
    return f"{head}.{b64url(json.dumps(payload).encode())}.{sig}"


# --- The issuer -------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/keys":
            self.send_error(404)
            return
        body = json.dumps(jwk_set()).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        print(f"issuer: {self.address_string()} {fmt % args}", file=sys.stderr, flush=True)


def serve() -> None:
    KEYS_DIR.mkdir(parents=True, exist_ok=True)
    if not (KEYS_DIR / "k1.pem").exists():
        new_key("k1")
    print(f"issuer: publishing {KEYS_DIR} at :{PORT}/keys", flush=True)
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()


if __name__ == "__main__":
    if sys.argv[1:] != ["serve"]:
        sys.exit("usage: issuer.py serve")
    serve()
