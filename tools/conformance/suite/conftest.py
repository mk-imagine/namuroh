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
from urllib.parse import urlencode

import pytest

import issuer
from contract import Contract, valid_value, validator, wire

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


def sibling(op, method: str):
    """The operation with the same path and another method, or None."""
    return next((o for o in OPERATIONS if o.template == op.template and o.method == method), None)


def conditions(op, params: dict | None) -> dict:
    """What a conditional write (If-Match, If-None-Match) needs to go ahead on
    the page as it is now: the ETag of the GET on the same path, which the
    contract must have, as If-Match; or, when that finds nothing, If-None-Match: *
    if the operation takes it. Nothing when the GET answers anything else."""
    reader = sibling(op, "get")
    if reader is None:
        raise ValueError(f"{op.name} is conditional, so the suite needs a GET {op.template} for its ETag")
    # The write's own path: its examples, or the values it's sent with.
    r = call(reader, token(), params={**{n: p.example for n, p in op.params.items()}, **(params or {})})
    if r.status == 200 and r.headers.get("ETag") and "if-match" in op.headers:
        return {"If-Match": r.headers["ETag"]}
    if r.status == 404 and "if-none-match" in op.headers:
        return {"If-None-Match": "*"}
    return {}


def ensure(op) -> None:
    """Makes what the operation's example path names exist, with the PUT on the
    same path and a valid body: so a DELETE there has something to delete."""
    writer = sibling(op, "put")
    if writer is None:
        raise ValueError(f"the suite can't make {op.template} exist for {op.name}: no PUT on that path")
    r = call(writer, token())
    assert 200 <= r.status < 300, f"making {writer.path} for {op.name}: {r.status} {r.raw[:200]!r}"


def url(op, params: dict | None = None, query: list[tuple[str, str]] | None = None,
        without: str | None = None) -> str:
    """Where a request for an operation goes. Every request the suite sends
    gets its address here, so a required query parameter is on all of them,
    with its example, and each check breaks one rule alone (ADR 0008, revised
    2026-12-28): unless query gives it a value, or without names it.
    Path parameters are the contract's examples, unless params gives others.
    query is (name, value) pairs, so one can be given twice."""
    given = {name for name, _ in query or []}
    pairs = [(p.name, wire(p.example)) for p in op.query.values()
             if p.required and p.name != without and p.name not in given]
    pairs += query or []
    return ENV["TARGET_URL"] + op.concrete(**(params or {})) + ("?" + urlencode(pairs) if pairs else "")


def call(op, token: str | None = None, body=..., header: str | None = None,
         params: dict | None = None, conditional: dict | None = None,
         query: list[tuple[str, str]] | None = None, without: str | None = None,
         chunked: bool = False) -> Response:
    """Sends one request for an operation. body=... sends a valid body when the
    operation takes one; a token is sent as a bearer token unless header says how.
    params, query and without say what the address holds beside the contract's
    examples (url()): an optional query parameter is sent only when query
    gives it, a required one always, unless without names it.
    A conditional write sends what lets it go ahead (conditions()), and a
    DELETE on its example path first makes that exist (ensure()), so each
    call has something to delete; unless `conditional` gives the headers to
    send, when the call is sent as it is.
    chunked sends the body as the gateway sends every write
    (reqwest::Body::wrap_stream, services/gateway/src/web.rs): with
    Transfer-Encoding: chunked and no Content-Length, here in two chunks."""
    if op.method == "delete" and params is None and conditional is None:
        ensure(op)
    headers = conditional if conditional is not None else conditions(op, params) if op.conditional else {}
    if body is ...:
        body = valid_value(CONTRACT, op.request) if op.request else None
        send = op.request is not None
    else:
        send = True
    data = json.dumps(body).encode() if send else None
    if chunked and data is not None:
        # urllib sends a body it can't measure, such as a list, chunked: one
        # chunk for each item.
        half = len(data) // 2
        data = [data[:half], data[half:]]
    req = urllib.request.Request(url(op, params, query, without), data=data, method=op.method.upper())
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for name, value in headers.items():
        req.add_header(name, value)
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
    """The response's body matches what the contract says for its status: the
    status's own response, else its range's (4XX), else default's. A 2xx the
    contract has none for fails; a test that expects an error status checks it."""
    key = op.response(resp.status)
    if key is None:
        if 200 <= resp.status < 300:
            pytest.fail(f"{op.name}: {resp.status} isn't in the contract")
        return
    schema = op.responses[key]
    if schema is None:
        # A response the contract gives no body, such as 204: none sent.
        assert resp.raw == b"", f"{op.name} {resp.status}: a body the contract doesn't have: {resp.raw[:200]!r}"
        return
    assert resp.headers.get("Content-Type", "").startswith("application/json"), \
        f"{op.name} {resp.status}: Content-Type {resp.headers.get('Content-Type')!r}"
    try:
        body = resp.json()
    except ValueError:
        pytest.fail(f"{op.name} {resp.status}: the body isn't JSON: {resp.raw[:200]!r}")
    errors = [e.message for e in validator(schema).iter_errors(body)]
    where = "" if key == resp.status else f"'s {key}"
    assert not errors, f"{op.name} {resp.status}: the body breaks the contract{where}: {errors}; body {str(body)[:300]}"


def token(**changes) -> str:
    """A valid token for a new user, signed with k1, with any claim changed."""
    return issuer.sign(issuer.claims(ENV["ISSUER"], ENV["AUDIENCE"], ENV["GROUP"], **changes), "k1")


def payload(**changes) -> dict:
    return issuer.claims(ENV["ISSUER"], ENV["AUDIENCE"], ENV["GROUP"], **changes)


def ids(ops):
    return [op.name for op in ops]
