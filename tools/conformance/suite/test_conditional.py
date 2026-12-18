"""Conditional writes (RFC 9110, section 13): an operation that takes If-Match
is a write made on a version, so a change made since, in another tab, is
never overwritten unseen. With a valid token, on its example path, made to
exist first: a stale If-Match gets 412, no condition 428, and If-None-Match: *
412, each when the operation lists it; and a refused write changes nothing,
so the version (ETag) is the same after."""

import pytest

from conftest import SECURED, call, conforms, ensure, sibling, token

CONDITIONAL = [op for op in SECURED if "if-match" in op.headers]
STALE = '"conformance-stale"'


def version(op) -> str:
    r = call(sibling(op, "get"), token())
    assert r.status == 200 and r.headers.get("ETag"), f"GET {op.path}: {r.status}, ETag {r.headers.get('ETag')!r}"
    return r.headers["ETag"]


def refused(op, conditional: dict, status: int) -> None:
    ensure(op)
    before = version(op)
    resp = call(op, token(), conditional=conditional)
    assert resp.status == status, f"{op.name} with {conditional or 'no condition'}: {resp.status} {resp.raw[:200]!r}"
    conforms(op, resp)
    assert version(op) == before, f"{op.name} with {conditional or 'no condition'} changed the page"


STALE_OPS = [op for op in CONDITIONAL if 412 in op.statuses]


@pytest.mark.parametrize("op", STALE_OPS, ids=[op.name for op in STALE_OPS])
def test_stale_version_412(op):
    refused(op, {"If-Match": STALE}, 412)


UNCONDITIONAL_OPS = [op for op in CONDITIONAL if 428 in op.statuses]


@pytest.mark.parametrize("op", UNCONDITIONAL_OPS, ids=[op.name for op in UNCONDITIONAL_OPS])
def test_no_condition_428(op):
    refused(op, {}, 428)


CREATE_OPS = [op for op in CONDITIONAL if "if-none-match" in op.headers and 412 in op.statuses]


@pytest.mark.parametrize("op", CREATE_OPS, ids=[op.name for op in CREATE_OPS])
def test_create_over_an_existing_one_412(op):
    refused(op, {"If-None-Match": "*"}, 412)
