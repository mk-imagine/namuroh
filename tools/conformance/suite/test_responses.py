"""Every operation's success, for a new user, matches the contract. A new user
has no data, so this catches an empty list sent as null instead of []."""

import pytest

from conftest import SECURED, call, conforms, ids, token


@pytest.mark.parametrize("op", SECURED, ids=ids(SECURED))
def test_new_user_gets_a_conforming_answer(op):
    resp = call(op, token())
    assert 200 <= resp.status < 300, f"{op.name}: {resp.status} {resp.raw[:200]!r}"
    conforms(op, resp)
