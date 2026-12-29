"""Query parameters (in: query), from the contract, on every operation that
declares one; with a valid token if it's secured. Each parameter's example
is accepted, alone and all together, and the answer matches the contract; a
number's bounds are accepted, since they're inclusive, and an integer's
example written with a zero fraction, since JSON Schema counts it an
integer; a parameter the operation doesn't declare is ignored, as unknown
fields are. When the operation lists 400, each value that breaks a
parameter's schema by one rule (`NaN` for a number, a number spelled as JSON
doesn't write one, such as `+5` or `.5`, a final newline for a pattern, a day
no month has for a date, and a value outside an enum among them), a parameter
given twice, a required one left out, and two in the wrong order
(x-namuroh-at-most), gets 400 with the error shape. A query parameter takes
its example as a path parameter does; an optional one with none is left
unchecked, and its skip says so.

"Alone" is beside the operation's required parameters, which every request
carries (conftest.url()). A value other than the example goes with one for
each parameter it must keep an order with (contract.beside()), so it breaks
no order against the service's default for the other."""

import pytest

from conftest import CONTRACT, OPERATIONS, call, conforms, ids, token, url
from contract import beside, broken_query, out_of_order, query_bounds, query_zero_fraction, wire

UNKNOWN = "a_param_from_the_future"
NO_EXAMPLE = [(op, p) for op in OPERATIONS for p in op.query.values() if p.example is None]
# Only the parameters with an example, and the operations with one or more.
CHECKED = [(op, {n: p for n, p in op.query.items() if p.example is not None}) for op in OPERATIONS]
CHECKED = [(op, q) for op, q in CHECKED if q]
WITH_QUERY = [op for op, _ in CHECKED]


def send(op, pairs, without=None):
    """The answer, and the address it came from, for a failure to show."""
    resp = call(op, token() if op.secured else None, query=pairs, without=without)
    return resp, f"{op.method.upper()} {url(op, query=pairs, without=without)}"


def accepted(op, pairs):
    resp, sent = send(op, pairs)
    assert 200 <= resp.status < 300, f"{sent}: {resp.status} {resp.raw[:200]!r}"
    conforms(op, resp)


@pytest.mark.parametrize("op,param", NO_EXAMPLE, ids=[f"{op.name}?{p.name}" for op, p in NO_EXAMPLE])
def test_unchecked_without_an_example(op, param):
    pytest.skip(f"{op.name}: query parameter {param.name!r} has no example (its example, "
                "or its schema's examples), so the suite can't check it")


GOOD = [(op, [(p.name, wire(p.example))]) for op, q in CHECKED for p in q.values()]
GOOD += [(op, beside(CONTRACT, op, p.name, value)) for op, q in CHECKED for p in q.values()
         for value in [*query_bounds(CONTRACT, p).values(), *query_zero_fraction(CONTRACT, p).values()]]


@pytest.mark.parametrize("op,pairs", GOOD,
                         ids=[f"{op.name}?" + "&".join(f"{n}={v}" for n, v in pairs) for op, pairs in GOOD])
def test_valid_value_accepted(op, pairs):
    accepted(op, pairs)


@pytest.mark.parametrize("op,q", CHECKED, ids=ids(WITH_QUERY))
def test_all_examples_and_an_unknown_one(op, q):
    assert UNKNOWN not in op.query
    accepted(op, [(p.name, wire(p.example)) for p in q.values()] + [(UNKNOWN, "1")])


REFUSING = [(op, q) for op, q in CHECKED if 400 in op.statuses]
# Each case: the operation, what it breaks, the pairs sent, and the required
# parameter left out.
BROKEN = [(op, f"{p.name} {why}", beside(CONTRACT, op, p.name, value), None)
          for op, q in REFUSING for p in q.values() for why, value in broken_query(CONTRACT, p).items()]
BROKEN += [(op, f"{p.name} given twice", [(p.name, value), *beside(CONTRACT, op, p.name, value)], None)
           for op, q in REFUSING for p in q.values() for value in [wire(p.example)]]
BROKEN += [(op, f"no {p.name}", [], p.name) for op, q in REFUSING for p in q.values() if p.required]
BROKEN += [(op, what, pairs, None) for op, _ in REFUSING for what, pairs in out_of_order(CONTRACT, op).items()]


@pytest.mark.parametrize("op,what,pairs,without", BROKEN, ids=[f"{op.name}: {what}" for op, what, _, _ in BROKEN])
def test_broken_query_400(op, what, pairs, without):
    resp, sent = send(op, pairs, without)
    assert resp.status == 400, f"{sent}: {resp.status} {resp.raw[:200]!r}"
    conforms(op, resp)
