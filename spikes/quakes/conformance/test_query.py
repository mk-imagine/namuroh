"""Query parameters (in: query), from the contract: each one's example is
accepted, alone and all together, and the answer matches the contract; a
parameter the operation doesn't declare is ignored, as unknown fields are;
and, when the operation lists 400, each value that breaks a parameter's
schema by one rule, or a parameter given twice, gets 400 with the error
shape."""
import math
import urllib.error
import urllib.request
from urllib.parse import urlencode

import pytest

from conftest import CONTRACT, ENV, OPERATIONS, Response, conforms, token


def query_params(op):
    item = CONTRACT.openapi["paths"][op.template]
    out = {}
    for p in [*item.get("parameters", []), *item[op.method].get("parameters", [])]:
        p = CONTRACT.resolve(p)
        if p.get("in") == "query":
            schema = CONTRACT.target(CONTRACT.resolve(p.get("schema", {})))
            example = p.get("example", (schema.get("examples") or [None])[0])
            if example is None:
                raise ValueError(f"{op.name}: query parameter {p['name']!r} needs an example")
            out[p["name"]] = (schema, example)
    return out


def get(op, pairs):
    url = ENV["TARGET_URL"] + op.path + ("?" + urlencode(pairs) if pairs else "")
    req = urllib.request.Request(url, method=op.method.upper())
    if op.secured:
        req.add_header("Authorization", f"Bearer {token()}")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return Response(r.status, r.headers, r.read())
    except urllib.error.HTTPError as e:
        return Response(e.code, e.headers, e.read())


WITH_QUERY = [(op, query_params(op)) for op in OPERATIONS if op.method == "get"]
WITH_QUERY = [(op, q) for op, q in WITH_QUERY if q]


def broken(schema, example):
    kind = schema.get("type")
    out = {}
    if kind in ("number", "integer"):
        out["not a number"] = "text"
        if kind == "integer":
            out["not an integer"] = str(example) + ".5"
        for bound, step, toward in (("minimum", -1, -math.inf), ("maximum", 1, math.inf)):
            if bound in schema:
                v = schema[bound] + step if kind == "integer" else math.nextafter(schema[bound], toward)
                out[f"past its {bound}"] = repr(v)
    if kind == "string":
        if "maxLength" in schema:
            out["too long"] = "a" * (schema["maxLength"] + 1)
    return out


GOOD = [(op, name, ex) for op, q in WITH_QUERY for name, (_, ex) in q.items()]


@pytest.mark.parametrize("op,name,value", GOOD, ids=[f"{op.name}?{n}={v}" for op, n, v in GOOD])
def test_each_example_accepted(op, name, value):
    resp = get(op, [(name, value)])
    assert 200 <= resp.status < 300, f"{op.name}?{name}={value}: {resp.status} {resp.raw[:200]!r}"
    conforms(op, resp)


@pytest.mark.parametrize("op,q", WITH_QUERY, ids=[op.name for op, _ in WITH_QUERY])
def test_all_examples_and_an_unknown_one(op, q):
    resp = get(op, [(n, ex) for n, (_, ex) in q.items()] + [("a_param_from_the_future", "1")])
    assert 200 <= resp.status < 300, f"{op.name}: {resp.status} {resp.raw[:200]!r}"
    conforms(op, resp)


BROKEN = [(op, name, why, v) for op, q in WITH_QUERY if 400 in op.statuses
          for name, (schema, ex) in q.items() for why, v in broken(schema, ex).items()]
BROKEN += [(op, name, "given twice", None) for op, q in WITH_QUERY if 400 in op.statuses for name in q]


@pytest.mark.parametrize("op,name,why,value", BROKEN, ids=[f"{op.name}: {n} {w}" for op, n, w, _ in BROKEN])
def test_broken_query_400(op, name, why, value):
    q = next(q for o, q in WITH_QUERY if o is op)
    pairs = [(name, q[name][1])] * 2 if value is None else [(name, value)]
    resp = get(op, pairs)
    assert resp.status == 400, f"{op.name}?{urlencode(pairs)}: {resp.status} {resp.raw[:200]!r}"
    conforms(op, resp)
