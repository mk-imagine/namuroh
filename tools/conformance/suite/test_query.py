"""Query parameters (in: query), from the contract, on every operation that
declares one; with a valid token if it's secured. Each parameter's example
is accepted, alone and all together, and the answer matches the contract; a
number's bounds are accepted, since they're inclusive, and an integer's
example written with a zero fraction, since JSON Schema counts it an
integer; a parameter the operation doesn't declare is ignored, as unknown
fields are. When the operation lists 400, each value that breaks a
parameter's schema by one rule (`NaN` for a number, a number spelled as JSON
doesn't write one, such as `+5` or `.5`, and a final newline for a pattern
among them), and a parameter given twice, gets 400 with the error shape. A
query parameter takes its example as a path parameter does; an optional one
with none is left unchecked, and its skip says so."""

from urllib.parse import urlencode

import pytest

from conftest import CONTRACT, OPERATIONS, call, conforms, ids, token
from contract import broken_query, query_bounds, query_zero_fraction, wire

UNKNOWN = "a_param_from_the_future"
NO_EXAMPLE = [(op, p) for op in OPERATIONS for p in op.query.values() if p.example is None]
# Only the parameters with an example, and the operations with one or more.
CHECKED = [(op, {n: p for n, p in op.query.items() if p.example is not None}) for op in OPERATIONS]
CHECKED = [(op, q) for op, q in CHECKED if q]
WITH_QUERY = [op for op, _ in CHECKED]


def send(op, pairs):
    return call(op, token() if op.secured else None, query=pairs)


def accepted(op, pairs):
    resp = send(op, pairs)
    assert 200 <= resp.status < 300, f"{op.name}?{urlencode(pairs)}: {resp.status} {resp.raw[:200]!r}"
    conforms(op, resp)


@pytest.mark.parametrize("op,param", NO_EXAMPLE, ids=[f"{op.name}?{p.name}" for op, p in NO_EXAMPLE])
def test_unchecked_without_an_example(op, param):
    pytest.skip(f"{op.name}: query parameter {param.name!r} has no example (its example, "
                "or its schema's examples), so the suite can't check it")


GOOD = [(op, p.name, wire(p.example)) for op, q in CHECKED for p in q.values()]
GOOD += [(op, p.name, value) for op, q in CHECKED for p in q.values()
         for value in [*query_bounds(CONTRACT, p).values(), *query_zero_fraction(CONTRACT, p).values()]]


@pytest.mark.parametrize("op,name,value", GOOD, ids=[f"{op.name}?{n}={v}" for op, n, v in GOOD])
def test_valid_value_accepted(op, name, value):
    accepted(op, [(name, value)])


@pytest.mark.parametrize("op,q", CHECKED, ids=ids(WITH_QUERY))
def test_all_examples_and_an_unknown_one(op, q):
    assert UNKNOWN not in op.query
    accepted(op, [(p.name, wire(p.example)) for p in q.values()] + [(UNKNOWN, "1")])


BROKEN = [(op, p.name, why, value) for op, q in CHECKED if 400 in op.statuses
          for p in q.values() for why, value in broken_query(CONTRACT, p).items()]
BROKEN += [(op, p.name, "given twice", None) for op, q in CHECKED if 400 in op.statuses
           for p in q.values()]


@pytest.mark.parametrize("op,name,why,value", BROKEN, ids=[f"{op.name}: {n} {w}" for op, n, w, _ in BROKEN])
def test_broken_query_400(op, name, why, value):
    pairs = [(name, wire(op.query[name].example))] * 2 if value is None else [(name, value)]
    resp = send(op, pairs)
    assert resp.status == 400, f"{op.name}?{urlencode(pairs)}: {resp.status} {resp.raw[:200]!r}"
    conforms(op, resp)
