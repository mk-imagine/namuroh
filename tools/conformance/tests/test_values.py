"""The suite's own tests of the values ADR 0008's revision of 2026-12-22 adds
(#201): `NaN` where a number goes, a pattern's value with a final newline, an
integer written with a zero fraction, and a body sent chunked; and its
revision of 2026-12-23's, a query number spelled as JSON doesn't write one.
Offline, against fixture/; no service runs. Most contracts have none of these
in a body yet, so this is where those cases are checked."""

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

HERE = Path(__file__).resolve().parent
os.environ["CONTRACT_DIR"] = str(HERE / "fixture")
sys.path.insert(0, str(HERE.parent / "suite"))

import conftest  # noqa: E402  the suite's helpers, reading fixture/
from contract import (  # noqa: E402
    Param, broken_bodies, broken_query, ecma_search, final_newline, lenient_spellings,
    query_zero_fraction, valid_value, validator, zero_fractions,
)

CONTRACT = conftest.CONTRACT
OPS = {op.template: op for op in conftest.OPERATIONS}
LIST = OPS["/things"]           # an integer, a number and a pattern in the query
PUT = OPS["/things/{name}"]     # a pattern in the path, and NewThing as its body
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
