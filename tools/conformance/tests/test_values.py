"""The suite's own tests of the values ADR 0008's revision of 2026-12-22 adds
(#201): `NaN` where a number goes, a pattern's value with a final newline, an
integer written with a zero fraction, and a body sent chunked; and its
revision of 2026-12-23's, a query number spelled as JSON doesn't write one;
and its revision of 2026-12-28's, required query parameters and pairs in
order, with a date's and an enum's broken values. Offline, against fixture/;
no service runs (test_service.py runs the suite against a stand-in). Most
contracts have none of these yet, so this is where those cases are checked."""

import json
import math
import os
import re
import socket
import sys
import threading
from pathlib import Path
from urllib.parse import urlencode

import pytest
import yaml

HERE = Path(__file__).resolve().parent
os.environ["CONTRACT_DIR"] = str(HERE / "fixture")
sys.path.insert(0, str(HERE.parent / "suite"))

import conftest  # noqa: E402  the suite's helpers, reading fixture/
from contract import (  # noqa: E402
    Contract, Operation, Param, beside, broken_bodies, broken_query, ecma_search, final_newline,
    lenient_spellings, out_of_order, query_zero_fraction, valid_value, validator, zero_fractions,
)

CONTRACT = conftest.CONTRACT
OPS = {op.template: op for op in conftest.OPERATIONS}
LIST = OPS["/things"]           # an integer, a number and a pattern in the query
PUT = OPS["/things/{name}"]     # a pattern in the path, and NewThing as its body
VALUE = OPS["/games/{name}/value"]   # a required query parameter, two pairs, a date and an enum
GOOD = {"kind": "game-a", "count": 1, "weight": 0.5}


@pytest.mark.parametrize("pattern,value,python,ecma", [
    ("^[a-z0-9-]{1,32}$", "game-a\n", True, False),   # the case: Python's $ takes a final newline
    ("^[a-z0-9-]{1,32}$", "game-a", True, True),
    ("^https://", "https://x\n", True, True),         # no end anchor
    ("^[a-z\\s]+$", "a b\n", True, True),             # \s takes a newline
    ("^a[$]$", "a$", True, True),                     # a $ in a class is a character
    ("^a\\$$", "a$\n", True, False),                  # so is an escaped one
])
def test_ecma_search_reads_dollar_as_the_end(pattern, value, python, ecma):
    assert (re.search(pattern, value) is not None) is python
    assert ecma_search(pattern, value) is ecma


def test_a_pattern_without_an_example_has_no_valid_value():
    with pytest.raises(ValueError, match="a string with a pattern needs an example"):
        valid_value(CONTRACT, {"type": "string", "pattern": "^[a-z]+$"})


def test_the_valid_body_takes_the_patterns_example():
    assert valid_value(CONTRACT, PUT.request) == GOOD
    assert validator(PUT.request).is_valid(GOOD)


def test_a_body_is_sent_nan_where_a_number_goes():
    bodies = broken_bodies(CONTRACT, PUT.request)
    for name in ("count", "weight", "spare"):
        body = bodies[f"{name} NaN"]
        assert math.isnan(body[name]) and f'"{name}": NaN' in json.dumps(body)
    assert "label NaN" not in bodies and "kind NaN" not in bodies


def test_a_body_is_sent_a_final_newline_where_a_pattern_refuses_it():
    bodies = broken_bodies(CONTRACT, PUT.request)
    assert bodies["kind with a final newline"] == {**GOOD, "kind": "game-a\n"}
    # The suite's validator takes it: hence ecma_search.
    assert validator(PUT.request).is_valid(bodies["kind with a final newline"])
    for name in ("link", "words", "label"):
        assert f"{name} with a final newline" not in bodies


def test_a_body_integer_is_sent_with_a_zero_fraction():
    bodies = zero_fractions(CONTRACT, PUT.request)
    assert bodies == {"count written 1.0": {**GOOD, "count": 1.0},
                      "spare written 3.0": {**GOOD, "spare": 3.0}}
    for body in bodies.values():
        assert validator(PUT.request).is_valid(body)
    assert '"count": 1.0' in json.dumps(bodies["count written 1.0"])


def test_a_query_number_or_integer_is_sent_nan():
    assert broken_query(CONTRACT, LIST.query["limit"])["written NaN"] == "NaN"
    assert broken_query(CONTRACT, LIST.query["max_weight"])["written NaN"] == "NaN"
    assert "written NaN" not in broken_query(CONTRACT, LIST.query["after"])


def test_a_query_number_is_sent_spellings_json_does_not_write():
    """`+5`, `05`, `5.` and `.5` (ADR 0008, revised 2026-12-23), each kept
    only where its lenient reading is valid, so only the grammar refuses it."""
    assert lenient_spellings(CONTRACT, LIST.query["max_weight"]) == {
        "with a plus sign": "+2.5",
        "with a leading zero": "02.5",
        "with no digit after the point": "2.",
        "with no digit before the point": ".5",
    }
    # 0.5 is no integer, so `.5` would be refused for that alone.
    assert lenient_spellings(CONTRACT, LIST.query["limit"]) == {
        "with a plus sign": "+10",
        "with a leading zero": "010",
        "with no digit after the point": "10.",
    }
    assert lenient_spellings(CONTRACT, LIST.query["after"]) == {}
    lon = Param("lon", {"type": "number", "minimum": -180, "maximum": 180}, -130)
    assert lenient_spellings(CONTRACT, lon) == {
        "with a plus sign": "+130",
        "with a leading zero": "-0130",
        "with no digit after the point": "-130.",
        "with no digit before the point": "-.5",
    }
    small = Param("small", {"type": "number", "minimum": 1, "maximum": 3}, 2)
    assert "with no digit before the point" not in lenient_spellings(CONTRACT, small)
    for name in ("limit", "max_weight"):
        broken = broken_query(CONTRACT, LIST.query[name])
        for why, value in lenient_spellings(CONTRACT, LIST.query[name]).items():
            assert broken[why] == value
    # Quoted as it is sent: an unquoted plus is a space in a query.
    assert urlencode([("max_weight", "+2.5")]) == "max_weight=%2B2.5"


def test_a_query_pattern_is_sent_a_final_newline():
    assert broken_query(CONTRACT, LIST.query["after"])["with a final newline"] == "game-a\n"
    assert "with a final newline" not in broken_query(CONTRACT, LIST.query["limit"])


def test_a_query_integer_is_sent_with_a_zero_fraction():
    assert query_zero_fraction(CONTRACT, LIST.query["limit"]) == {"written with a zero fraction": "10.0"}
    assert query_zero_fraction(CONTRACT, LIST.query["max_weight"]) == {}
    assert query_zero_fraction(CONTRACT, LIST.query["after"]) == {}


def test_a_path_pattern_is_sent_a_final_newline_quoted():
    value = final_newline(CONTRACT, PUT.params["name"].schema, PUT.params["name"].example)
    assert value == "game-a\n"
    assert PUT.concrete(name=value) == "/things/game-a%0A"


def test_a_chunked_body_is_sent_as_the_gateway_sends_it(monkeypatch):
    """Transfer-Encoding: chunked, no Content-Length, in two chunks that make
    the valid body, to a listener that records the request."""
    listener = socket.create_server(("127.0.0.1", 0))
    raw = bytearray()

    def serve():
        conn, _ = listener.accept()
        with conn:
            while not raw.endswith(b"\r\n0\r\n\r\n"):
                part = conn.recv(65536)
                if not part:
                    break
                raw.extend(part)
            conn.sendall(b"HTTP/1.1 201 Created\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")

    server = threading.Thread(target=serve, daemon=True)
    server.start()
    monkeypatch.setenv("TARGET_URL", f"http://127.0.0.1:{listener.getsockname()[1]}")
    try:
        assert conftest.call(PUT, chunked=True).status == 201
    finally:
        server.join(5)
        listener.close()
    head, _, rest = bytes(raw).partition(b"\r\n\r\n")
    lines = head.decode().lower().split("\r\n")
    assert lines[0] == "put /things/game-a http/1.1"
    assert "transfer-encoding: chunked" in lines
    assert not any(line.startswith("content-length:") for line in lines)
    chunks = []
    while True:
        size, _, rest = rest.partition(b"\r\n")
        if int(size, 16) == 0:
            break
        chunks.append(rest[: int(size, 16)])
        rest = rest[int(size, 16) + 2:]
    assert len(chunks) == 2 and all(chunks)
    assert json.loads(b"".join(chunks)) == GOOD


def test_a_required_query_parameter_is_in_every_address(monkeypatch):
    monkeypatch.setenv("TARGET_URL", "")
    here = "/games/game-a/value"
    assert conftest.url(VALUE) == f"{here}?jackpot=500000000"
    assert conftest.url(VALUE, params={"name": "x"}) == "/games/x/value?jackpot=500000000"
    assert conftest.url(VALUE, query=[("filing", "joint")]) == f"{here}?jackpot=500000000&filing=joint"
    # A check's own value for it goes alone, or twice when it is given twice.
    assert conftest.url(VALUE, query=[("jackpot", "text")]) == f"{here}?jackpot=text"
    assert conftest.url(VALUE, query=[("jackpot", "1"), ("jackpot", "1")]) == f"{here}?jackpot=1&jackpot=1"
    assert conftest.url(VALUE, without="jackpot") == here
    assert conftest.url(LIST) == "/things"      # none of its own is required


def test_a_default_is_read_where_the_service_can_use_it():
    assert VALUE.query["min_share"].default == 20 and VALUE.query["max_share"].default == 50
    assert VALUE.query["cash"].default is None and VALUE.query["jackpot"].required
    p = {"name": "p", "in": "query", "required": True, "schema": {"type": "integer", "default": 1}, "example": 2}
    assert CONTRACT.param("/x", p).default is None      # never left out


@pytest.mark.parametrize("name,value,others", [
    ("cash", "10000000000", {"jackpot": "10000000000"}),     # its maximum: the other moves up to it
    ("cash", "1", {"jackpot": "500000000"}),                 # its minimum: the other's example will do
    ("jackpot", "1000000", {"cash": "1000000"}),
    ("jackpot", "10000000000", {"cash": "240000000"}),
    ("max_share", "0", {"min_share": "0"}),
    ("jackpot", "999999", {"cash": "999999"}),               # broken, but in order
    ("cash", "240000000.5", {"jackpot": "500000000"}),
    ("jackpot", "text", {"cash": "240000000"}),              # no number to be in order with
    ("jackpot", "NaN", {"cash": "240000000"}),
    ("cash", "10000000001", {"jackpot": "10000000000"}),     # past both ranges: no jackpot is enough
    ("filing", "joint", {}),                                 # in no pair
])
def test_a_value_goes_beside_one_that_keeps_the_order(name, value, others):
    assert beside(CONTRACT, VALUE, name, value) == [(name, value), *others.items()]


def number_op(at_most: dict, **schemas) -> Operation:
    """An operation with these query parameters, each a schema and an example."""
    return Operation("get", "/x", None, {}, secured=False, at_most=at_most, query={
        name: Param(name, schema, example, default=schema.get("default"))
        for name, (schema, example) in schemas.items()})


def test_the_order_holds_through_a_chain_and_a_shared_end():
    whole = {"type": "integer", "minimum": 0, "maximum": 9}
    chain = number_op({"a": "b", "b": "c"}, a=(whole, 2), b=(whole, 4), c=(whole, 6))
    assert dict(beside(CONTRACT, chain, "a", "9")) == {"a": "9", "b": "9", "c": "9"}
    assert dict(beside(CONTRACT, chain, "b", "5")) == {"b": "5", "c": "6", "a": "2"}
    assert dict(beside(CONTRACT, chain, "c", "0")) == {"c": "0", "a": "0", "b": "0"}
    shared = number_op({"a": "c", "b": "c"}, a=(whole, 2), b=(whole, 4), c=(whole, 6))
    assert dict(beside(CONTRACT, shared, "c", "3")) == {"c": "3", "a": "2", "b": "3"}
    assert dict(beside(CONTRACT, shared, "a", "9")) == {"a": "9", "c": "9"}


def test_an_integer_beside_a_number_is_rounded_to_keep_the_order():
    whole, real = {"type": "integer", "minimum": 0, "maximum": 9}, {"type": "number", "minimum": 0, "maximum": 9}
    assert beside(CONTRACT, number_op({"a": "b"}, a=(real, 1.5), b=(whole, 2)), "a", "4.5")[1] == ("b", "5")
    assert beside(CONTRACT, number_op({"a": "b"}, a=(whole, 2), b=(real, 7.5)), "b", "1.5")[1] == ("a", "1")


def test_two_in_the_wrong_order_are_each_valid():
    """As near as can be, so an order that is off by one is caught; and one
    alone against the other's default, which only min_share and max_share have."""
    assert out_of_order(CONTRACT, VALUE) == {
        "cash over jackpot": [("cash", "500000001"), ("jackpot", "500000000")],
        "min_share over max_share": [("min_share", "60.00000000000001"), ("max_share", "60")],
        "min_share over max_share's default": [("min_share", "50.00000000000001")],
        "max_share under min_share's default": [("max_share", "19.999999999999996")],
    }
    for pairs in out_of_order(CONTRACT, VALUE).values():
        for name, value in pairs:
            assert validator(VALUE.query[name].schema).is_valid(json.loads(value))
    assert out_of_order(CONTRACT, LIST) == {}


def test_the_wrong_order_moves_whichever_value_has_room():
    def pair(low, high):
        return out_of_order(CONTRACT, number_op({"a": "b"}, a=low, b=high))["a over b"]

    def whole(low, high):
        return {"type": "integer", "minimum": low, "maximum": high}

    assert pair((whole(0, 5), 3), (whole(0, 9), 9)) == [("a", "3"), ("b", "2")]
    assert pair((whole(0, 5), 1), (whole(3, 9), 9)) == [("a", "5"), ("b", "3")]
    with pytest.raises(ValueError, match="says a is at most b, but no valid a is over a valid b"):
        pair((whole(0, 3), 1), (whole(3, 9), 9))


def test_a_date_is_sent_days_that_are_not_dates():
    assert broken_query(CONTRACT, VALUE.query["on"]) == {
        "an impossible date": "2026-02-30",
        "a date with a time": "2026-12-01T00:00:00Z",
        "a date with another separator": "2026/12/01",
    }


@pytest.mark.parametrize("schema,example,value", [
    ({"type": "string", "enum": ["single", "joint"]}, "single", "SINGLE"),
    ({"type": "string", "enum": ["a", "A"]}, "a", "ax"),                      # the other case is in it
    ({"type": "string", "enum": ["2026", "2027"], "maxLength": 4}, "2026", "202"),   # no case, no room
    ({"type": "integer", "enum": [2, 5], "minimum": 1, "maximum": 5}, 5, "1"),
])
def test_an_enum_is_sent_one_value_outside_it(schema, example, value):
    assert broken_query(CONTRACT, Param("p", schema, example)) == {"outside its enum": value}


def test_an_enum_the_suite_cannot_break_is_an_error():
    with pytest.raises(ValueError, match="the suite can't break p's enum"):
        broken_query(CONTRACT, Param("p", {"type": "boolean", "enum": [True]}, True))


def changed(tmp_path, change) -> list[Operation]:
    """The fixture's operations, read after a change to its openapi.yaml: a
    function of the paths."""
    openapi = yaml.safe_load((HERE / "fixture" / "openapi.yaml").read_text())
    change(openapi["paths"])
    (tmp_path / "openapi.yaml").write_text(yaml.safe_dump(openapi))
    (tmp_path / "contract.json").write_text((HERE / "fixture" / "contract.json").read_text())
    return Contract(tmp_path).operations()


def parameter(paths, name) -> dict:
    return next(p for p in paths["/games/{name}/value"]["get"]["parameters"] if p["name"] == name)


def test_a_required_query_parameter_without_an_example_is_an_error(tmp_path):
    with pytest.raises(ValueError, match=r"/games/\{name\}/value: query parameter 'jackpot' needs an example"):
        changed(tmp_path, lambda paths: parameter(paths, "jackpot").pop("example"))


@pytest.mark.parametrize("at_most,message", [
    ({"cash": "jackpots"}, "names 'jackpots', which isn't one of the operation's query parameters"),
    ({"prize": "jackpot"}, "names 'prize', which isn't one of the operation's query parameters"),
    ({"cash": "name"}, "names 'name', which isn't one of the operation's query parameters"),   # in the path
    ({"cash": ["jackpot"]}, "names ['jackpot'], which isn't one of the operation's query parameters"),
    ({"filing": "jackpot"}, "names 'filing', whose type is string, not number or integer"),
    ({"cash": "on"}, "names 'on', whose type is string, not number or integer"),
    (["cash", "jackpot"], "must map a query parameter to the one it may not exceed, not be ['cash', 'jackpot']"),
    ({"cash": "cash"}, "goes in a circle: cash at most cash"),
    ({"cash": "jackpot", "jackpot": "cash"}, "goes in a circle: cash at most jackpot at most cash"),
    ({"jackpot": "cash"},
     "says jackpot is at most cash, but jackpot's example, 500000000, is over cash's example, 240000000"),
])
def test_a_map_the_suite_cannot_check_is_an_error_in_the_contract(tmp_path, at_most, message):
    with pytest.raises(ValueError, match=re.escape(f"GET /games/{{name}}/value: x-namuroh-at-most {message}")):
        changed(tmp_path, lambda paths: paths["/games/{name}/value"]["get"].update({"x-namuroh-at-most": at_most}))


def test_a_pair_without_a_400_is_an_error_in_the_contract(tmp_path):
    with pytest.raises(ValueError, match="x-namuroh-at-most needs the operation to list 400"):
        changed(tmp_path, lambda paths: paths["/games/{name}/value"]["get"]["responses"].pop("400"))


@pytest.mark.parametrize("name,change,message", [
    ("cash", {"example": None}, "names 'cash', which needs an example"),
    # Sent alone, each would break the order against the default.
    ("min_share", {"example": 55}, "min_share's example, 55, is over max_share's default, 50"),
    ("max_share", {"example": 15}, "min_share's default, 20, is over max_share's example, 15"),
    # A maximum no jackpot is enough for, so it could never be accepted.
    ("cash", {"schema": {"type": "integer", "minimum": 1, "maximum": 10000000001}},
     "cash's maximum, 10000000001, is over jackpot's maximum, 10000000000"),
])
def test_a_pair_its_own_values_break_is_an_error_in_the_contract(tmp_path, name, change, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        changed(tmp_path, lambda paths: parameter(paths, name).update(change))
