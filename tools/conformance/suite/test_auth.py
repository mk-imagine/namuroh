"""ADR 0007's checks, on every operation the contract secures: what a direct
caller can try, and what the service must refuse (items 1-7), plus a key
rotation (item 9)."""

import time

import pytest

import issuer
from conftest import ENV, SECURED, call, conforms, ids, payload, token

# Each case: a name, and a function giving the Authorization header's value.
UNAUTHORIZED = {
    "no Authorization header": lambda: None,
    "another scheme": lambda: "Basic " + token(),
    "a bearer with no token": lambda: "Bearer ",
    "not a JWT": lambda: "Bearer not-a-token",
    "another key under the real key ID": lambda: "Bearer " + issuer.sign(
        payload(), "k1", key=issuer.rsa.generate_private_key(public_exponent=65537, key_size=2048)),
    "alg none": lambda: "Bearer " + issuer.unsigned(payload(), "k1"),
    "HS256 keyed with the public key": lambda: "Bearer " + issuer.hs256_with_public_key(payload(), "k1"),
    "a changed payload": lambda: "Bearer " + issuer.changed_payload(token(), groups=[ENV["GROUP"], "admin"],
                                                                     namuroh_uid="00000000-0000-4000-8000-000000000000"),
    "expired, past any allowed leeway": lambda: "Bearer " + token(exp=int(time.time()) - 60),
    "no expiry": lambda: "Bearer " + token(exp=None),
    "another issuer": lambda: "Bearer " + token(iss=ENV["ISSUER"] + "-other"),
    "no issuer": lambda: "Bearer " + token(iss=None),
    "another service's audience": lambda: "Bearer " + token(aud="another-service"),
    "no audience": lambda: "Bearer " + token(aud=None),
    "no namuroh_uid": lambda: "Bearer " + token(namuroh_uid=None),
    "a namuroh_uid that isn't a UUID": lambda: "Bearer " + token(namuroh_uid="alice"),
    "a namuroh_uid in capitals": lambda: "Bearer " + token(namuroh_uid="2B1F6A4E-8C3D-4F5A-9B7E-0D1C2E3F4A5B"),
}


@pytest.mark.parametrize("case", list(UNAUTHORIZED))
@pytest.mark.parametrize("op", SECURED, ids=ids(SECURED))
def test_refused_401(op, case):
    header = UNAUTHORIZED[case]()
    resp = call(op, header=header) if header is not None else call(op)
    assert resp.status == 401, f"{op.name} with {case}: {resp.status} {resp.raw[:200]!r}"
    assert resp.headers.get("WWW-Authenticate", "").lower().startswith("bearer"), \
        f"{op.name} with {case}: no WWW-Authenticate: Bearer"
    conforms(op, resp)


@pytest.mark.parametrize("op", SECURED, ids=ids(SECURED))
def test_wrong_group_403(op):
    resp = call(op, token(groups=["another-group"]))
    assert resp.status == 403, f"{op.name} outside the group: {resp.status} {resp.raw[:200]!r}"
    conforms(op, resp)


@pytest.mark.parametrize("op", SECURED, ids=ids(SECURED))
def test_no_groups_403(op):
    resp = call(op, token(groups=None))
    assert resp.status == 403, f"{op.name} with no groups: {resp.status} {resp.raw[:200]!r}"


ACCEPTED = {
    "a valid token": lambda: token(),
    "the audience in an array": lambda: token(aud=["another-service", ENV["AUDIENCE"]]),
    "other claims it doesn't read": lambda: token(sub="ignored", email="ignored@example.test", nbf=None),
    "a scheme in lower case": None,
}


@pytest.mark.parametrize("case", list(ACCEPTED))
@pytest.mark.parametrize("op", SECURED, ids=ids(SECURED))
def test_accepted(op, case):
    if ACCEPTED[case] is None:
        resp = call(op, header="bearer " + token())
    else:
        resp = call(op, ACCEPTED[case]())
    assert 200 <= resp.status < 300, f"{op.name} with {case}: {resp.status} {resp.raw[:200]!r}"
    conforms(op, resp)


@pytest.mark.skipif(not SECURED, reason="no secured operation")
def test_key_rotation():
    """A token under a key the service hasn't seen is accepted once the issuer
    publishes the key, with no restart (ADR 0007, item 9). The service may
    refresh for an unknown key ID once a minute, so this is the suite's only
    unknown key ID."""
    kid = f"k-rotated-{int(time.time())}"
    issuer.new_key(kid)
    op = SECURED[0]
    resp = call(op, issuer.sign(payload(), kid))
    assert 200 <= resp.status < 300, f"{op.name} under a new key {kid}: {resp.status} {resp.raw[:200]!r}"
