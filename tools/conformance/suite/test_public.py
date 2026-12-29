"""Public operations (security: []) and path parameters. A public operation
answers with no token, as the contract says; its required query parameters
are sent, with their examples (conftest.url()). A path parameter that breaks
its schema gets 400, its example with a final newline against a pattern
among them, and a valid one that names nothing 404, when the operation lists
them; on a secured operation, with a valid token."""

import pytest

from conftest import CONTRACT, PUBLIC, SECURED, call, conforms, ids, token
from contract import absent_param, broken_params, final_newline


@pytest.mark.parametrize("op", PUBLIC, ids=ids(PUBLIC))
def test_public_answers_with_no_token(op):
    resp = call(op)
    assert 200 <= resp.status < 300, f"{op.name} at {op.path} with no token: {resp.status} {resp.raw[:200]!r}"
    conforms(op, resp)


WITH_PARAMS = [op for op in PUBLIC + SECURED if op.params]

BROKEN = [(op, p, name, value) for op in WITH_PARAMS if 400 in op.statuses
          for p in op.params.values() for name, value in broken_params(CONTRACT, p).items()]
# Sent quoted, %0A, unlike broken_params()'s values.
BROKEN += [(op, p, "with a final newline", value) for op in WITH_PARAMS if 400 in op.statuses
           for p in op.params.values() if (value := final_newline(CONTRACT, p.schema, p.example)) is not None]


@pytest.mark.parametrize("op,param,name,value", BROKEN,
                         ids=[f"{op.name}: {p.name} {name}" for op, p, name, _ in BROKEN])
def test_broken_path_param_400(op, param, name, value):
    resp = call(op, token() if op.secured else None, params={param.name: value})
    assert resp.status == 400, f"{op.concrete(**{param.name: value})}: {resp.status} {resp.raw[:200]!r}"
    conforms(op, resp)


ABSENT = [(op, p) for op in WITH_PARAMS if 404 in op.statuses for p in op.params.values()]


@pytest.mark.parametrize("op,param", ABSENT, ids=[f"{op.name}: {p.name} absent" for op, p in ABSENT])
def test_absent_path_param_404(op, param):
    value = absent_param(CONTRACT, param)
    resp = call(op, token() if op.secured else None, params={param.name: value})
    assert resp.status == 404, f"{op.concrete(**{param.name: value})}: {resp.status} {resp.raw[:200]!r}"
    conforms(op, resp)
