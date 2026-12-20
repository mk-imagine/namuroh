"""Request checks against the contract itself (ADR 0008), as rules 3 and 4
have TypeScript and Rust check theirs: the schema is the check, compiled from
contract.json once at start, and the generated msgspec types are the shape.

Bodies: at most MAX_BODY bytes; then msgspec's JSON parser, which refuses
what Python's json module lets through (NaN, Infinity, 1e400 read as
infinity, and lone surrogates, which Oracle would store as U+FFFD); then
`null` by name, as Go's DecodeJSON does; then jsonschema-rs against the
shape (ECMA-262 patterns, formats checked); then msgspec.convert into the
generated type.

Queries and path parameters: each declared parameter read as the type its
schema gives, numbers by the JSON grammar, a parameter given twice refused,
undeclared ones ignored; then the object checked like a body (quake watch's
rule 4, services/quakes/src/check.rs)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import unquote_plus

import jsonschema_rs
import msgspec

from . import contract

MAX_BODY = 64 * 1024
NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
CONTRACT_FILE = Path(__file__).with_name("contract.json")

# The shapes a request carries, each checked before it's typed, and its type.
CHECKED = {"NewPick": contract.NewPick, "GameQuery": contract.GameQuery, "GameId": contract.GameId}


class BadRequest(Exception):
    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


class Contract:
    def __init__(self, skip_schema_check: bool = False):
        root = json.loads(CONTRACT_FILE.read_text(encoding="utf-8"))
        self.defs = root["$defs"]
        self.skip = skip_schema_check
        self.validators = {
            name: jsonschema_rs.Draft202012Validator(
                {"$schema": "https://json-schema.org/draft/2020-12/schema", "$defs": self.defs,
                 "$ref": f"#/$defs/{name}"},
                validate_formats=True)
            for name in CHECKED
        }

    def validate(self, name: str, value) -> None:
        for e in self.validators[name].iter_errors(value):
            path = "/".join(str(p) for p in e.instance_path)
            raise BadRequest(f"{path}: {e.message}" if path else e.message)

    def body(self, name: str, raw: bytes):
        """A request body, checked, as its generated type."""
        if len(raw) > MAX_BODY:
            raise BadRequest(f"the body is over {MAX_BODY} bytes")
        if not raw.strip():
            raise BadRequest("the body is empty")
        if self.skip:   # the mutation: the generated types alone
            try:
                return msgspec.json.decode(raw, type=CHECKED[name])
            except msgspec.DecodeError as e:
                raise BadRequest(str(e)) from None
        try:
            value = msgspec.json.decode(raw)
        except msgspec.DecodeError as e:
            raise BadRequest(f"the body isn't JSON: {e}") from None
        if value is None:
            raise BadRequest("the body is null")
        self.validate(name, value)
        # strict=False only so a JSON Schema integer written 5.0 becomes 5;
        # the schema has already refused every other mismatch.
        return msgspec.convert(value, CHECKED[name], strict=False)

    def query(self, name: str, raw: str):
        """A query string, read parameter by parameter as its schema's type."""
        props = self.defs[name].get("properties", {})
        seen: dict[str, object] = {}
        for pair in raw.split("&") if raw else []:
            if not pair:
                continue
            key, _, text = pair.partition("=")
            try:
                key, text = unquote_plus(key, errors="strict"), unquote_plus(text, errors="strict")
            except UnicodeDecodeError:
                raise BadRequest("the query isn't UTF-8") from None
            if key not in props:
                continue
            if key in seen:
                raise BadRequest(f"{key} is given twice")
            seen[key] = self._typed(key, props[key], text)
        if self.skip:
            try:
                return msgspec.convert(seen, CHECKED[name])
            except msgspec.ValidationError as e:
                raise BadRequest(str(e)) from None
        self.validate(name, seen)
        return msgspec.convert(seen, CHECKED[name], strict=False)

    def _typed(self, key: str, schema: dict, text: str):
        kind = schema.get("type")
        if kind in ("number", "integer"):
            if not NUMBER.fullmatch(text):
                raise BadRequest(f"{key} must be a number")
            try:
                return msgspec.json.decode(text)
            except msgspec.DecodeError:
                raise BadRequest(f"{key} is out of range") from None
        if kind == "boolean":
            if text not in ("true", "false"):
                raise BadRequest(f"{key} must be true or false")
            return text == "true"
        return text

    def param(self, name: str, text: str) -> str:
        """A path parameter, already percent-decoded by the router."""
        if self.skip:
            try:
                return msgspec.convert(text, CHECKED[name])
            except msgspec.ValidationError as e:
                raise BadRequest(str(e)) from None
        self.validate(name, text)
        return text
