"""ADR 0008's body checks, on every operation that takes a body: a body that
breaks the contract gets 400, with the contract's error shape, and a valid
one is accepted, an integer written `1.0` included, and sent chunked too.
`null` is the case generated decoders let through (rule 2)."""

import json
import urllib.error
import urllib.request

import pytest

from conftest import CONTRACT, ENV, WITH_BODY, call, conforms, ids, token
from contract import broken_bodies, valid_value, zero_fractions

CASES = [(op, name, body) for op in WITH_BODY for name, body in broken_bodies(CONTRACT, op.request).items()]


@pytest.mark.parametrize("op,name,body", CASES, ids=[f"{op.name}: {name}" for op, name, _ in CASES])
def test_broken_body_400(op, name, body):
    resp = call(op, token(), body=body)
    assert resp.status == 400, f"{op.name} with {name}: {resp.status} {resp.raw[:200]!r}"
    conforms(op, resp)


def raw(op, data: bytes):
    req = urllib.request.Request(ENV["TARGET_URL"] + op.path, data=data, method=op.method.upper())
    req.add_header("Authorization", f"Bearer {token()}")
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


@pytest.mark.parametrize("op", WITH_BODY, ids=ids(WITH_BODY))
def test_not_json_400(op):
    assert raw(op, b"{not json") == 400


@pytest.mark.parametrize("op", WITH_BODY, ids=ids(WITH_BODY))
def test_two_json_values_400(op):
    good = json.dumps(valid_value(CONTRACT, op.request))
    assert raw(op, (good + good).encode()) == 400


@pytest.mark.parametrize("op", WITH_BODY, ids=ids(WITH_BODY))
def test_empty_body_400(op):
    assert raw(op, b"") == 400


@pytest.mark.parametrize("op", WITH_BODY, ids=ids(WITH_BODY))
def test_unknown_fields_ignored(op):
    """Schemas stay open (ADR 0008): a field the service doesn't know is ignored."""
    body = {**valid_value(CONTRACT, op.request), "a_field_from_the_future": 1}
    resp = call(op, token(), body=body)
    assert 200 <= resp.status < 300, f"{op.name} with an unknown field: {resp.status} {resp.raw[:200]!r}"
    conforms(op, resp)


ZERO_FRACTIONS = [(op, name, body) for op in WITH_BODY for name, body in zero_fractions(CONTRACT, op.request).items()]


@pytest.mark.parametrize("op,name,body", ZERO_FRACTIONS, ids=[f"{op.name}: {name}" for op, name, _ in ZERO_FRACTIONS])
def test_integer_with_a_zero_fraction_accepted(op, name, body):
    """JSON Schema counts `1.0` an integer, so it is one in every language
    (ADR 0008, revised 2026-12-22)."""
    resp = call(op, token(), body=body)
    assert 200 <= resp.status < 300, f"{op.name} with {name}: {resp.status} {resp.raw[:200]!r}"
    conforms(op, resp)


@pytest.mark.parametrize("op", WITH_BODY, ids=ids(WITH_BODY))
def test_chunked_answered_as_whole(op):
    """A valid body sent chunked, as the gateway sends every write, is answered
    as the same body sent whole. The first write, sent whole, makes what the
    path names exist, so the two after it, chunked and whole, find the same."""
    first = call(op, token())
    assert 200 <= first.status < 300, f"{op.name}: {first.status} {first.raw[:200]!r}"
    chunked = call(op, token(), chunked=True)
    whole = call(op, token())
    assert chunked.status == whole.status, \
        f"{op.name} chunked: {chunked.status} {chunked.raw[:200]!r}; whole: {whole.status}"
    conforms(op, chunked)
