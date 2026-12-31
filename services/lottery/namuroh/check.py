"""Requests checked against the contract itself (ADR 0008, rule 7), as the
TypeScript and Rust services check theirs: the schema is the check, compiled
from contract.json once at start, and the generated msgspec types are the
shape.

Bodies: msgspec's JSON parser first, which refuses what Python's json module
lets through (NaN, Infinity, 1e400 read as infinity, and lone surrogates,
which Oracle would store as U+FFFD); then `null` by name, as Go's DecodeJSON
does; then jsonschema-rs against the shape, which reads patterns as ECMA-262
does and checks formats; then msgspec.convert into the generated type. The
size cap comes before all of it, as the body arrives (web.read_body).

Queries and path parameters: each declared parameter read as the type its
schema gives, numbers by the JSON grammar, a parameter given twice refused,
undeclared ones ignored; then the whole checked like a body.

A refusal never repeats what was sent, in the answer or the log: it names
the parameter and the rule it broke (ADR 0025, section 4)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote_to_bytes

import jsonschema_rs
import msgspec

NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
MASK = "the value"   # what a refusal says in the value's place


class BadRequest(Exception):
    """A request the contract refuses: 400. `where` is the parameter, or the
    field of the body; `rule` the schema's keyword it broke, or a word of
    this module's; `why` the answer's text."""

    def __init__(self, where: str, rule: str, why: str) -> None:
        super().__init__(why)
        self.where = where
        self.rule = rule
        self.why = why


class Contract:
    """contract.json, with a validator for each shape under $defs."""

    def __init__(self, path: Path) -> None:
        self.defs: dict[str, dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))["$defs"]
        self.validators = {
            name: jsonschema_rs.Draft202012Validator(
                {"$schema": "https://json-schema.org/draft/2020-12/schema", "$defs": self.defs,
                 "$ref": f"#/$defs/{name}"},
                validate_formats=True, ignore_unknown_formats=False, mask=MASK, offline=True)
            for name in self.defs
        }

    def _validate(self, shape: str, value: object, where: str = "") -> None:
        """The first rule the value breaks, if any, refused."""
        for e in self.validators[shape].iter_errors(value):
            at = "/".join([*([where] if where else []), *(str(p) for p in e.instance_path)])
            raise BadRequest(at or "body", e.kind.name, f"{at}: {e.message}" if at else e.message)

    def body[S: msgspec.Struct](self, shape: type[S], raw: bytes) -> S:
        """A request's body, checked, as its generated type."""
        if not raw.strip():
            raise BadRequest("body", "empty", "the body is empty")
        try:
            value = msgspec.json.decode(raw)
        except (msgspec.DecodeError, UnicodeDecodeError):
            raise BadRequest("body", "json", "the body isn't JSON") from None
        if value is None:
            raise BadRequest("body", "null", "the body is null")
        self._validate(shape.__name__, value)
        # strict=False only so a JSON Schema integer written 5.0 becomes 5:
        # the schema has already refused every other mismatch.
        return msgspec.convert(value, shape, strict=False)

    def query[S: msgspec.Struct](self, shape: type[S], raw: bytes) -> S:
        """A query string, as the request line has it, checked, as its
        generated type."""
        declared = self.defs[shape.__name__].get("properties", {})
        given: dict[str, object] = {}
        for pair in raw.split(b"&"):
            if not pair:
                continue
            key, _, text = pair.partition(b"=")
            name, value = _decoded(key), _decoded(text)
            if name not in declared:
                continue
            if name in given:
                raise BadRequest(name, "once", f"{name}: given twice")
            given[name] = _typed(name, self._target(declared[name]), value)
        self._validate(shape.__name__, given)
        return msgspec.convert(given, shape, strict=False)

    def param(self, name: str, shape: str, text: str) -> str:
        """A path parameter, percent-decoded by the router, checked against
        the shape under $defs."""
        self._validate(shape, text, name)
        return text

    def _target(self, schema: dict[str, Any]) -> dict[str, Any]:
        """The schema a property's $ref points at, for the type it gives."""
        while "$ref" in schema:
            schema = self.defs[schema["$ref"].removeprefix("#/$defs/")]
        return schema


def _decoded(text: bytes) -> str:
    try:
        return unquote_to_bytes(text.replace(b"+", b" ")).decode("utf-8")
    except UnicodeDecodeError:
        raise BadRequest("query", "utf-8", "the query isn't UTF-8") from None


def _typed(name: str, schema: dict[str, Any], text: str) -> object:
    """The text as the type its schema gives. Never int() or float(), which
    take `+5`, ` 5`, `5_0`, `NaN` and other alphabets' digits."""
    kind = schema.get("type")
    if kind in ("number", "integer"):
        if not NUMBER.fullmatch(text):
            raise BadRequest(name, "type", f"{name}: {MASK} is not a number")
        try:
            return msgspec.json.decode(text)
        except msgspec.DecodeError:
            raise BadRequest(name, "range", f"{name}: {MASK} is past any number") from None
    if kind == "boolean":
        if text not in ("true", "false"):
            raise BadRequest(name, "type", f"{name}: {MASK} is not true or false")
        return text == "true"
    return text
