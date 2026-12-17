"""The conformance suite's settings and shared helpers (#37).

Environment:
  TARGET_URL      the service under test, such as http://whoami:8080
  CONTRACT_DIR    its contract folder (openapi.yaml, contract.json)
  ISSUER          the iss the service is configured to trust
  AUDIENCE        the service's audience
  GROUP           the service's group
  KEYS_DIR        the issuer's keys, shared with issuer.py
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from email.message import Message
from pathlib import Path

import pytest

import issuer
from contract import Contract, valid_value, validator

ENV = os.environ
CONTRACT = Contract(Path(ENV["CONTRACT_DIR"]))
OPERATIONS = CONTRACT.operations()
SECURED = [op for op in OPERATIONS if op.secured]
PUBLIC = [op for op in OPERATIONS if not op.secured]
WITH_BODY = [op for op in SECURED if op.request is not None]
# Every token the suite sends, for run.sh's check that the service never logs one.
SENT = Path(ENV.get("SENT_TOKENS", str(issuer.KEYS_DIR / "sent-tokens.txt")))


@dataclass
class Response:
    status: int
    headers: Message  # case-insensitive, as HTTP header names are
    raw: bytes

    def json(self):
        return json.loads(self.raw)


def call(op, token: str | None = None, body=..., header: str | None = None,
         params: dict | None = None) -> Response:
    """Sends one request for an operation. body=... sends a valid body when the
    operation takes one; a token is sent as a bearer token unless header says how.
    Path parameters are the contract's examples, unless params gives others."""
    if body is ...:
        body = valid_value(CONTRACT, op.request) if op.request else None
        send = op.request is not None
    else:
        send = True
    data = json.dumps(body).encode() if send else None
    req = urllib.request.Request(ENV["TARGET_URL"] + op.concrete(**(params or {})), data=data, method=op.method.upper())
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if header is not None:
        req.add_header("Authorization", header)
    elif token is not None:
        req.add_header("Authorization", f"Bearer {token}")
    sent = token or (header.split(" ", 1)[1] if header and " " in header else None)
    if sent:
        with SENT.open("a") as f:
            parts = sent.split(".")
            f.write((parts[-1] or parts[1]) if len(parts) == 3 else sent)
            f.write("\n")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return Response(r.status, r.headers, r.read())
    except urllib.error.HTTPError as e:
        return Response(e.code, e.headers, e.read())


def conforms(op, resp: Response) -> None:
    """The response's body matches what the contract says for its status."""
    schema = op.responses.get(resp.status)
    if schema is None:
        if 200 <= resp.status < 300:
            pytest.fail(f"{op.name}: {resp.status} isn't in the contract")
        return
    assert resp.headers.get("Content-Type", "").startswith("application/json"), \
        f"{op.name} {resp.status}: Content-Type {resp.headers.get('Content-Type')!r}"
    try:
        body = resp.json()
    except ValueError:
        pytest.fail(f"{op.name} {resp.status}: the body isn't JSON: {resp.raw[:200]!r}")
    errors = [e.message for e in validator(schema).iter_errors(body)]
    assert not errors, f"{op.name} {resp.status}: the body breaks the contract: {errors}; body {str(body)[:300]}"


def token(**changes) -> str:
    """A valid token for a new user, signed with k1, with any claim changed."""
    return issuer.sign(issuer.claims(ENV["ISSUER"], ENV["AUDIENCE"], ENV["GROUP"], **changes), "k1")


def payload(**changes) -> dict:
    return issuer.claims(ENV["ISSUER"], ENV["AUDIENCE"], ENV["GROUP"], **changes)


def ids(ops):
    return [op.name for op in ops]
