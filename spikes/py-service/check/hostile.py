"""Hostile inputs against three ways a Python service could check a body or
a query, offline (no service, no database), in the check image:

  service   what the spike does (pyspike/check.py): msgspec's JSON parser,
            null refused, jsonschema-rs against contract.json, msgspec.convert
  types     the generated msgspec Structs alone (ADR 0008's Python row today:
            "Python checks what it decodes (msgspec)")
  py-js     msgspec's parser, null refused, then Python's jsonschema (4.26.0,
            the conformance suite's own validator, with formats) in place of
            jsonschema-rs: what the parser fixes apart from the validator
  obvious   the standard library's json.loads, then Python's jsonschema

Each case says what the contract means: JSON Schema 2020-12, ECMA-262
patterns (as Ajv and the Rust crate read them), and ADR 0008's refusals
(text that isn't strict JSON, null, lone surrogates). Prints a table and
each column's wrong answers; exits 1 if the service's column has any.

  docker run --rm --network none <check image> /app/check/hostile.py"""

import json
import sys

import jsonschema
import msgspec

from pyspike import check, contract

GOOD = {"game_id": "game-a", "label": "a", "quantity": 1, "amount": 0.5}


def body(**changes) -> str:
    return json.dumps({**GOOD, **changes})


def raw(text: str) -> str:
    return text


# name, the request's text, accepted (True) or refused (False) by the contract
BODIES = [
    ("valid", body(), True),
    ("an unknown field", body(extra=1), True),
    ("quantity 5.0 (a JSON Schema integer)", body().replace('"quantity": 1', '"quantity": 5.0'), True),
    ("quantity 1e0", body().replace('"quantity": 1', '"quantity": 1e0'), True),
    ("amount at its minimum 0.5", body(amount=0.5), True),
    ("amount at its maximum 1000", body(amount=1000), True),
    ("null", "null", False),
    ("an array", "[]", False),
    ("not JSON", "{not json", False),
    ("two values", body() + body(), False),
    ("empty", "", False),
    ("a byte-order mark first", "﻿" + body(), False),
    ("game_id ending in a newline", body(game_id="game-a\n"), False),
    ("game_id in Arabic-Indic digits", body(game_id="١٢"), False),
    ("game_id with a capital", body(game_id="Game-a"), False),
    ("game_id 33 characters", body(game_id="a" * 33), False),
    ("label empty", body(label=""), False),
    ("label 101 characters", body(label="a" * 101), False),
    ("label with a lone surrogate", raw('{"game_id":"game-a","label":"a\\ud800b","quantity":1,"amount":0.5}'), False),
    ("a key with a lone surrogate", raw('{"game_id":"game-a","label":"a","quantity":1,"amount":0.5,"\\udc00":1}'), False),
    ("quantity 0", body(quantity=0), False),
    ("quantity 11", body(quantity=11), False),
    ("quantity 1.5", body(quantity=1.5), False),
    ("quantity true", body(quantity=True), False),
    ("quantity \"1\"", body(quantity="1"), False),
    ("quantity 2^53 + 1", body().replace('"quantity": 1', '"quantity": 9007199254740993'), False),
    ("quantity twice, the last 99", body()[:-1] + ', "quantity": 99}', False),
    ("amount just under 0.5", body(amount=0.49999999999999994), False),
    ("amount just over 1000", body(amount=1000.0000000000001), False),
    ("amount NaN", raw('{"game_id":"game-a","label":"a","quantity":1,"amount":NaN}'), False),
    ("amount Infinity", raw('{"game_id":"game-a","label":"a","quantity":1,"amount":Infinity}'), False),
    ("amount -Infinity", raw('{"game_id":"game-a","label":"a","quantity":1,"amount":-Infinity}'), False),
    ("amount 1e400", raw('{"game_id":"game-a","label":"a","quantity":1,"amount":1e400}'), False),
    ("amount a string", body(amount="0.5"), False),
    ("no amount", json.dumps({k: v for k, v in GOOD.items() if k != "amount"}), False),
    ("amount null", body(amount=None), False),
]

# name, the query string, accepted by the contract
QUERIES = [
    ("limit=10", "limit=10", True),
    ("limit=10.0 (an integer)", "limit=10.0", True),
    ("limit=1e1", "limit=1e1", True),
    ("max_price=0", "max_price=0", True),
    ("max_price=100", "max_price=100", True),
    ("an undeclared parameter", "limit=10&other=x", True),
    ("limit=10.5", "limit=10.5", False),
    ("limit=0x10", "limit=0x10", False),
    ("limit=+5", "limit=%2B5", False),
    ("limit= 5", "limit=%205", False),
    ("limit=5_0", "limit=5_0", False),
    ("limit=Infinity", "limit=Infinity", False),
    ("limit=51", "limit=51", False),
    ("limit given twice", "limit=10&limit=10", False),
    ("max_price=NaN", "max_price=NaN", False),
    ("max_price=1e400", "max_price=1e400", False),
    ("max_price just over 100", "max_price=100.00000000000001", False),
    ("max_price=-5e-324", "max_price=-5e-324", False),
    ("max_price=١ (an Arabic-Indic one)", "max_price=%D9%A1", False),
]

SCHEMA = json.loads(check.CONTRACT_FILE.read_text())


def py_validator(name):
    return jsonschema.Draft202012Validator({**SCHEMA, "$ref": f"#/$defs/{name}"},
                                           format_checker=jsonschema.FormatChecker())


def verdict(fn) -> bool:
    try:
        fn()
        return True
    except Exception:
        return False


def service_body(text):
    check.Contract().body("NewPick", text.encode())


def types_body(text):
    check.Contract(skip_schema_check=True).body("NewPick", text.encode())


def pyjs_body(text):
    value = msgspec.json.decode(text.encode())
    if value is None or not py_validator("NewPick").is_valid(value):
        raise ValueError("invalid")


def obvious_body(text):
    value = json.loads(text)
    if not py_validator("NewPick").is_valid(value):
        raise ValueError("invalid")


def service_query(qs):
    check.Contract().query("GameQuery", qs)


def types_query(qs):
    check.Contract(skip_schema_check=True).query("GameQuery", qs)


def pyjs_query(qs):
    """The service's reader, with Python's jsonschema in place of jsonschema-rs."""
    def validate(name, value):
        if not py_validator(name).is_valid(value):
            raise ValueError("invalid")

    c = check.Contract()
    c.validate = validate
    c.query("GameQuery", qs)


def obvious_query(qs):
    """The usual hand-written reader: urllib's parse_qs, then int() or float()."""
    from urllib.parse import parse_qs
    q = {k: v[-1] for k, v in parse_qs(qs).items()}
    out = {}
    if "limit" in q:
        out["limit"] = int(q["limit"])
    if "max_price" in q:
        out["max_price"] = float(q["max_price"])
    if not py_validator("GameQuery").is_valid(out):
        raise ValueError("invalid")


def table(title, cases, fns):
    print(f"\n{title}")
    print(f"{'case':42} {'contract':9} " + " ".join(f"{n:8}" for n in fns))
    wrong = {n: [] for n in fns}
    for name, text, want in cases:
        row = []
        for n, fn in fns.items():
            got = verdict(lambda: fn(text))
            mark = ("accept" if got else "refuse") + (" " if got == want else "!")
            if got != want:
                wrong[n].append(name)
            row.append(f"{mark:8}")
        print(f"{name:42} {'accept' if want else 'refuse':9} " + " ".join(row))
    for n, names in wrong.items():
        print(f"  {n}: {len(names)} of {len(cases)} wrong" + (f": {'; '.join(names)}" if names else ""))
    return wrong


def main():
    b = table("Bodies (NewPick)", BODIES, {"service": service_body, "types": types_body, "py-js": pyjs_body, "obvious": obvious_body})
    q = table("Queries (GameQuery)", QUERIES, {"service": service_query, "types": types_query, "py-js": pyjs_query, "obvious": obvious_query})
    sys.exit(1 if b["service"] or q["service"] else 0)


if __name__ == "__main__":
    assert contract.NewPick   # the generated types are the ones built from the contract
    main()
