"""The check of a request against its contract (namuroh.check), on a contract
of the tests' own (shapes.json) with the kinds of field this service's own
doesn't have yet. The hostile inputs are the Python service spike's (tag
archive/spike-py-service, check/hostile.py): JSON Schema 2020-12, ECMA-262
patterns, and ADR 0008's refusals."""

import json
from pathlib import Path

import msgspec
import pytest
from msgspec import UNSET, UnsetType

from namuroh.check import BadRequest, Contract

CONTRACT = Contract(Path(__file__).with_name("shapes.json"))


class NewPick(msgspec.Struct):
    game_id: str
    label: str
    quantity: int
    amount: float


class GameQuery(msgspec.Struct):
    limit: int | UnsetType = UNSET
    max_price: float | UnsetType = UNSET
    sold: bool | UnsetType = UNSET
    on: str | UnsetType = UNSET


GOOD: dict[str, object] = {"game_id": "game-a", "label": "a", "quantity": 1, "amount": 0.5}


def body(**changes: object) -> str:
    return json.dumps({**GOOD, **changes})


def quantity(text: str) -> str:
    return body().replace('"quantity": 1', f'"quantity": {text}')


def amount(text: str) -> str:
    return body().replace('"amount": 0.5', f'"amount": {text}')


ACCEPTED = {
    "valid": body(),
    "an unknown field": body(extra=1),
    "quantity 5.0, a JSON Schema integer": quantity("5.0"),
    "quantity 1e0": quantity("1e0"),
    "amount at its minimum": body(amount=0.5),
    "amount at its maximum": body(amount=1000),
}
REFUSED = {
    "null": "null",
    "an array": "[]",
    "not JSON": "{not json",
    "two values": body() + body(),
    "empty": "",
    "only spaces": "  ",
    "a byte-order mark first": "\ufeff" + body(),
    "game_id ending in a newline": body(game_id="game-a\n"),
    "game_id in Arabic-Indic digits": body(game_id="\u0661\u0662"),
    "game_id with a capital": body(game_id="Game-a"),
    "game_id 33 characters": body(game_id="a" * 33),
    "label empty": body(label=""),
    "label 101 characters": body(label="a" * 101),
    "label with a lone surrogate": body().replace('"label": "a"', '"label": "a\\ud800b"'),
    "a key with a lone surrogate": body()[:-1] + ', "\\udc00": 1}',
    "quantity 0": body(quantity=0),
    "quantity 11": body(quantity=11),
    "quantity 1.5": body(quantity=1.5),
    "quantity true": body(quantity=True),
    "quantity a string": body(quantity="1"),
    "quantity 2^53 + 1": quantity("9007199254740993"),
    "quantity twice, the last 99": body()[:-1] + ', "quantity": 99}',
    "amount just under its minimum": body(amount=0.49999999999999994),
    "amount just over its maximum": body(amount=1000.0000000000001),
    "amount NaN": amount("NaN"),
    "amount Infinity": amount("Infinity"),
    "amount -Infinity": amount("-Infinity"),
    "amount 1e400": amount("1e400"),
    "amount a string": body(amount="0.5"),
    "no amount": json.dumps({k: v for k, v in GOOD.items() if k != "amount"}),
    "amount null": body(amount=None),
}


@pytest.mark.parametrize("raw", ACCEPTED.values(), ids=ACCEPTED.keys())
def test_accepts_a_body(raw: str) -> None:
    pick = CONTRACT.body(NewPick, raw.encode())
    assert type(pick.quantity) is int and type(pick.amount) is float


@pytest.mark.parametrize("raw", REFUSED.values(), ids=REFUSED.keys())
def test_refuses_a_body(raw: str) -> None:
    with pytest.raises(BadRequest):
        CONTRACT.body(NewPick, raw.encode())


def test_refuses_a_body_that_is_not_utf_8() -> None:
    with pytest.raises(BadRequest):
        CONTRACT.body(NewPick, body(label="?").encode().replace(b"?", b"\xff"))


@pytest.mark.parametrize("query, want", [
    ("", GameQuery()),
    ("&&", GameQuery()),
    ("limit=10", GameQuery(limit=10)),
    ("limit=10.0", GameQuery(limit=10)),
    ("limit=1e1", GameQuery(limit=10)),
    ("max_price=0", GameQuery(max_price=0.0)),
    ("max_price=100", GameQuery(max_price=100.0)),
    ("limit=10&other=x", GameQuery(limit=10)),
    ("other=x&other=y", GameQuery()),
    ("sold=true", GameQuery(sold=True)),
    ("on=2026-12-19", GameQuery(on="2026-12-19")),
    ("on=2024-02-29", GameQuery(on="2024-02-29")),
])
def test_reads_a_query(query: str, want: GameQuery) -> None:
    got = CONTRACT.query(GameQuery, query.encode())
    assert got == want
    assert got.limit is UNSET or type(got.limit) is int
    assert got.max_price is UNSET or type(got.max_price) is float


@pytest.mark.parametrize("query, where, rule", [
    ("limit=10.5", "limit", "type"),
    ("limit=0x10", "limit", "type"),
    ("limit=%2B5", "limit", "type"),
    ("limit=+5", "limit", "type"),
    ("limit=%205", "limit", "type"),
    ("limit=5_0", "limit", "type"),
    ("limit=05", "limit", "type"),
    ("limit=", "limit", "type"),
    ("limit", "limit", "type"),
    ("limit=Infinity", "limit", "type"),
    ("limit=51", "limit", "maximum"),
    ("limit=10&limit=10", "limit", "once"),
    ("max_price=NaN", "max_price", "type"),
    ("max_price=1e400", "max_price", "range"),
    ("max_price=100.00000000000001", "max_price", "maximum"),
    ("max_price=-5e-324", "max_price", "minimum"),
    ("max_price=%D9%A1", "max_price", "type"),
    ("sold=1", "sold", "type"),
    ("sold=True", "sold", "type"),
    ("on=2026-02-30", "on", "format"),
    ("on=2026-1-1", "on", "format"),
    ("on=2026-12-19%0A", "on", "format"),
    ("on=", "on", "format"),
    ("on=%FF", "query", "utf-8"),
])
def test_refuses_a_query(query: str, where: str, rule: str) -> None:
    with pytest.raises(BadRequest) as e:
        CONTRACT.query(GameQuery, query.encode())
    assert (e.value.where, e.value.rule) == (where, rule)


def test_checks_a_path_parameter() -> None:
    assert CONTRACT.param("game", "GameId", "game-a") == "game-a"
    for text in ("Game-a", "game-a\n", "a" * 33, "\u0661"):
        with pytest.raises(BadRequest) as e:
            CONTRACT.param("game", "GameId", text)
        assert e.value.where == "game"


@pytest.mark.parametrize("raw", [
    body(game_id="SECRET"), body(label="SECRET" * 20), body(quantity="SECRET"), body(amount=["SECRET"]),
    '"SECRET"', '["SECRET"]', '{"SECRET": 1}', "SECRET",
])
def test_a_refusal_never_repeats_a_body(raw: str) -> None:
    with pytest.raises(BadRequest) as e:
        CONTRACT.body(NewPick, raw.encode())
    assert "SECRET" not in f"{e.value.where} {e.value.rule} {e.value.why} {e.value!r}"


@pytest.mark.parametrize("query", [
    "limit=SECRET", "limit=7654321", "max_price=7654321", "sold=SECRET", "on=SECRET", "limit=1&limit=7654321",
])
def test_a_refusal_never_repeats_a_query(query: str) -> None:
    with pytest.raises(BadRequest) as e:
        CONTRACT.query(GameQuery, query.encode())
    said = f"{e.value.where} {e.value.rule} {e.value.why} {e.value!r}"
    assert "SECRET" not in said and "7654321" not in said


def test_a_format_it_cannot_check_stops_the_service(tmp_path: Path) -> None:
    """A misspelled format would otherwise check nothing."""
    path = tmp_path / "contract.json"
    path.write_text('{"$defs": {"A": {"type": "string", "format": "dat"}}}', encoding="utf-8")
    with pytest.raises(ValueError):
        Contract(path)
