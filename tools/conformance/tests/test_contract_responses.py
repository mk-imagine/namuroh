"""The suite's own tests (#218): how it reads an operation's responses, as
OpenAPI 3.1 defines them, and checks an answer against the one for its status:
the status's own, else its range's (4XX), else default's. Offline, against
fixture/, a contract made for them. tools/conformance/test.sh runs them in the
suite's image."""

import json
import os
import re
import sys
from email.message import Message
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
os.environ["CONTRACT_DIR"] = str(HERE / "fixture")
sys.path.insert(0, str(HERE.parent / "suite"))

import conftest  # noqa: E402  the suite's helpers, reading fixture/
from contract import response_key  # noqa: E402

OPS = {op.template: op for op in conftest.OPERATIONS}
EVERY_KIND = OPS["/every-kind"]          # a status, a range and default
STATUSES_ALONE = OPS["/statuses-alone"]  # statuses alone, as every real contract today


def test_every_kind_of_key_is_read():
    """default and a range are read, not a crash (#218); an extension is no response."""
    assert set(EVERY_KIND.responses) == {200, 204, 404, "4XX", "default"}
    assert EVERY_KIND.responses[204] is None


def test_statuses_are_the_ones_listed_by_number():
    """So a check that expects 400 doesn't run because 4XX or default is listed."""
    assert EVERY_KIND.statuses == {200, 204, 404}
    assert STATUSES_ALONE.statuses == {200, 404}


@pytest.mark.parametrize("status,key", [
    (200, 200), (204, 204), (404, 404),            # its own
    (400, "4XX"), (409, "4XX"), (499, "4XX"),      # its range
    (201, "default"), (302, "default"), (500, "default"), (503, "default"),
])
def test_a_status_gets_its_own_then_its_range_then_default(status, key):
    assert EVERY_KIND.response(status) == key


@pytest.mark.parametrize("status,key", [(200, 200), (404, 404), (201, None), (400, None), (500, None)])
def test_without_default_an_unlisted_status_has_none(status, key):
    assert STATUSES_ALONE.response(status) == key


@pytest.mark.parametrize("key", ["2xx", "6XX", "600", "20", "2000", "OK", "Default"])
def test_a_key_openapi_doesnt_allow_is_refused_by_name(key):
    with pytest.raises(ValueError, match=re.escape(f"GET /x: response {key!r} isn't a status")):
        response_key("GET /x", key)


def answer(status: int, body) -> conftest.Response:
    """An answer as the suite receives one: a JSON body, or none for None."""
    headers = Message()
    if body is not None:
        headers["Content-Type"] = "application/json"
    return conftest.Response(status, headers, b"" if body is None else json.dumps(body).encode())


ACCEPTED = [
    ("/every-kind", 500, {"error": "down"}, "default's shape"),
    ("/every-kind", 201, {"error": "odd"}, "default's shape, for a 2xx not listed"),
    ("/every-kind", 409, {"problem": "clash"}, "4XX's shape"),
    ("/every-kind", 404, {"error": "none"}, "its own shape, over 4XX's"),
    ("/every-kind", 200, {"things": []}, "its own shape"),
    ("/every-kind", 204, None, "no body"),
    ("/statuses-alone", 500, {"anything": 1}, "an error status not listed, which the test asserts itself"),
]


@pytest.mark.parametrize("path,status,body,why", ACCEPTED, ids=[f"{p} {s}: {w}" for p, s, _, w in ACCEPTED])
def test_conforms_accepts(path, status, body, why):
    conftest.conforms(OPS[path], answer(status, body))


REFUSED = [
    ("/every-kind", 500, {"problem": "down"}, "500: the body breaks the contract's default"),
    ("/every-kind", 201, {"things": []}, "201: the body breaks the contract's default"),
    ("/every-kind", 409, {"error": "clash"}, "409: the body breaks the contract's 4XX"),
    ("/every-kind", 404, {"problem": "none"}, "404: the body breaks the contract: "),
    ("/every-kind", 204, {"things": []}, "204: a body the contract doesn't have"),
    ("/statuses-alone", 201, {"things": []}, "201 isn't in the contract"),
]


@pytest.mark.parametrize("path,status,body,message", REFUSED, ids=[f"{p} {s}: {m}" for p, s, _, m in REFUSED])
def test_conforms_refuses(path, status, body, message):
    with pytest.raises((AssertionError, pytest.fail.Exception), match=re.escape(message)):
        conftest.conforms(OPS[path], answer(status, body))
