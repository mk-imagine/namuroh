"""Reads a service's contract (ADR 0008): its operations from openapi.yaml, and
its shapes from contract.json. Builds a valid body for each request schema,
and bodies that break it, one rule at a time; likewise for path and query
parameters, whose valid values are the contract's examples."""

from __future__ import annotations

import copy
import json
import math
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

import yaml
from jsonschema import Draft202012Validator, FormatChecker

METHODS = ("get", "put", "post", "patch", "delete")


@dataclass
class Param:
    name: str
    schema: dict              # resolved: validates on its own, $refs into contract.json included
    example: object           # as the contract gives it: a query parameter's may be a number,
                              # or None, when the contract gives a query parameter none


@dataclass
class Operation:
    method: str
    template: str             # as the contract has it, such as /published/{slug}
    request: dict | None      # the request body's schema, when it takes one
    responses: dict           # every response the contract lists, by its key: a status
                              # (200), a range ("4XX") or "default"; each its JSON body's
                              # schema, or None for one with no JSON body
    secured: bool
    params: dict = field(default_factory=dict)   # path parameter name -> Param
    query: dict = field(default_factory=dict)    # query parameter name -> Param
    headers: set = field(default_factory=set)    # header parameters' names, in lower case

    @property
    def statuses(self) -> set[int]:
        """The statuses the contract lists by number. A check that expects one,
        such as 400 for a broken parameter, runs only when the contract lists
        it so: a range or default doesn't say which status the service sends."""
        return {key for key in self.responses if isinstance(key, int)}

    def response(self, status: int) -> int | str | None:
        """The key of the contract's response for a status, as OpenAPI 3.1
        picks it: the status itself, else its range (4XX), else default, which
        describes every status the others don't. None when there is none."""
        return next((key for key in (status, f"{status // 100}XX", "default") if key in self.responses), None)

    @property
    def conditional(self) -> bool:
        """Whether it takes If-Match or If-None-Match: a write made on a version."""
        return bool(self.headers & {"if-match", "if-none-match"})

    @property
    def name(self) -> str:
        return f"{self.method.upper()} {self.template}"

    @property
    def path(self) -> str:
        """The path with each parameter's example."""
        return self.concrete()

    def concrete(self, **values) -> str:
        """The path with the given parameter values, the examples otherwise, URL-quoted."""
        def value(m):
            name = m.group(1)
            return quote(str(values.get(name, self.params[name].example)), safe="")
        return TEMPLATE.sub(value, self.template)


TEMPLATE = re.compile(r"\{([^{}]+)\}")
RESPONSE_KEY = re.compile(r"[1-5](?:[0-9]{2}|XX)")   # OpenAPI 3.1's, beside default


def response_key(name: str, key) -> int | str:
    """A key of an operation's responses, as OpenAPI 3.1 allows it: a status
    (200, quoted or not), a range of them ("4XX"), or "default"."""
    key = str(key)
    if key == "default":
        return key
    if not RESPONSE_KEY.fullmatch(key):
        raise ValueError(f"{name}: response {key!r} isn't a status, a range such as 4XX, or default")
    return key if key.endswith("XX") else int(key)


class Contract:
    def __init__(self, folder: Path):
        self.openapi = yaml.safe_load((folder / "openapi.yaml").read_text())
        self.shapes = json.loads((folder / "contract.json").read_text())

    def resolve(self, node: dict) -> dict:
        """Follows an OpenAPI $ref; a $ref into contract.json becomes a schema there."""
        while isinstance(node, dict) and "$ref" in node:
            ref = node["$ref"]
            if ref.startswith("contract.json#"):
                return {**self.shapes, "$ref": ref.removeprefix("contract.json")}
            if not ref.startswith("#/"):
                raise ValueError(f"unsupported $ref {ref}")
            node = self.openapi
            for part in ref[2:].split("/"):
                node = node[part]
        return node

    def operations(self) -> list[Operation]:
        default_security = self.openapi.get("security", [])
        out = []
        for path, item in self.openapi["paths"].items():
            for method in METHODS:
                op = item.get(method)
                if op is None:
                    continue
                params = self.path_params(path, item, op)
                request = None
                if "requestBody" in op:
                    body = self.resolve(op["requestBody"])
                    request = self.resolve(body["content"]["application/json"]["schema"])
                responses = {}
                for key, resp in op.get("responses", {}).items():
                    if str(key).startswith("x-"):
                        continue   # an extension, not a response
                    resp = self.resolve(resp)
                    content = resp.get("content", {}).get("application/json")
                    responses[response_key(f"{method.upper()} {path}", key)] = \
                        self.resolve(content["schema"]) if content else None
                # An empty requirement ({}) lets a caller in with no token.
                security = op.get("security", default_security)
                out.append(Operation(method, path, request, responses,
                                     secured=bool(security) and all(security),
                                     params=params,
                                     headers=self.header_params(item, op),
                                     query=self.query_params(path, item, op)))
        return out

    def declared(self, item: dict, op: dict, where: str) -> dict[str, dict]:
        """The operation's parameters in one place (in: path, query or header),
        by name, resolved; the operation's win over the path item's."""
        out = {}
        for p in [*item.get("parameters", []), *op.get("parameters", [])]:
            p = self.resolve(p)
            if p.get("in") == where:
                out[p["name"]] = p
        return out

    def param(self, path: str, p: dict, need_example: bool = True) -> Param:
        """A parameter with its schema and the example the suite calls it with:
        its example, or else its schema's first; which must keep the schema.
        A path parameter must have one; an optional query parameter may not,
        and is then left unchecked, a skip that says so."""
        name = p["name"]
        schema = self.resolve(p.get("schema", {}))
        example = p.get("example")
        if example is None:
            example = (self.target(schema).get("examples") or [None])[0]
        if example is None and not need_example:
            return Param(name, schema, None)
        if example is None:
            raise ValueError(f"{path}: {p['in']} parameter {name!r} needs an example (its example, "
                             "or its schema's examples), which the suite calls the operation with")
        errors = [e.message for e in validator(schema).iter_errors(example)]
        if errors:
            raise ValueError(f"{path}: {name!r}'s example {example!r} breaks its schema: {errors}")
        return Param(name, schema, example)

    def query_params(self, path: str, item: dict, op: dict) -> dict[str, Param]:
        """The operation's query parameters, each with its schema and example."""
        return {name: self.param(path, p, need_example=p.get("required", False))
                for name, p in self.declared(item, op, "query").items()}

    def header_params(self, item: dict, op: dict) -> set[str]:
        """The names of the operation's header parameters, or else the path item's."""
        return {name.lower() for name in self.declared(item, op, "header")}

    def path_params(self, path: str, item: dict, op: dict) -> dict[str, Param]:
        """Each {name} in the path, from the operation's parameters or else the
        path item's, with its schema and the example the suite calls it with."""
        declared = self.declared(item, op, "path")
        out = {}
        for name in TEMPLATE.findall(path):
            p = declared.get(name)
            if p is None:
                raise ValueError(f"{path}: no path parameter {name!r} declared")
            out[name] = self.param(path, p)
        return out

    def target(self, schema: dict) -> dict:
        """The schema a $ref inside contract.json points at, for building bodies."""
        while "$ref" in schema:
            node = self.shapes
            for part in schema["$ref"].removeprefix("#/").split("/"):
                node = node[part]
            schema = node
        return schema


def validator(schema: dict) -> Draft202012Validator:
    return Draft202012Validator(schema, format_checker=FormatChecker())


def valid_value(contract: Contract, schema: dict):
    """The smallest value that satisfies the schema. A number's is its minimum
    itself, when it has one, so an inclusive bound is tried. A string with a
    pattern is its schema's first example, which it must have: the suite
    can't write one for a pattern."""
    schema = contract.target(schema)
    kind = schema.get("type")
    if kind == "object":
        return {name: valid_value(contract, schema["properties"][name]) for name in schema.get("required", [])}
    if kind == "string" and "pattern" in schema:
        example = (schema.get("examples") or [None])[0]
        if example is None:
            raise ValueError(f"a string with a pattern needs an example (its schema's examples), "
                             f"which the suite sends as its valid value: {schema}")
        return example
    if kind == "string":
        return "a" * max(schema.get("minLength", 1), 1)
    if kind == "integer":
        return max(schema.get("minimum", 1), 1)
    if kind == "number":
        if "minimum" in schema:
            return schema["minimum"]
        return min(1, schema.get("maximum", 1))
    if kind == "array":
        return [valid_value(contract, schema["items"]) for _ in range(schema.get("minItems", 0))]
    if kind == "boolean":
        return True
    raise ValueError(f"the suite can't build a value for {schema}")


def broken_bodies(contract: Contract, schema: dict) -> dict[str, object]:
    """Bodies that break the schema, one rule each, named for the rule. A
    number's bounds are broken by the nearest double past each, so `<` written
    for `<=` (or the reverse) fails. A number or an integer is also sent
    `NaN`, which json.dumps writes and JSON doesn't have; a string with a
    pattern, its valid value with a final newline (final_newline())."""
    root = contract.target(schema)
    good = valid_value(contract, schema)
    out: dict[str, object] = {"null": None, "an array": [good], "a string": "text"}
    for name in root.get("required", []):
        body = copy.deepcopy(good)
        del body[name]
        out[f"no {name}"] = body
        out[f"{name} null"] = {**good, name: None}
    for name, prop in root.get("properties", {}).items():
        prop = contract.target(prop)
        kind = prop.get("type")
        wrong = 5 if kind == "string" else "text"
        out[f"{name} of the wrong type"] = {**good, name: wrong}
        if kind == "string":
            if prop.get("minLength", 0) > 0:
                out[f"{name} shorter than {prop['minLength']}"] = {**good, name: "a" * (prop["minLength"] - 1)}
            if "maxLength" in prop:
                out[f"{name} longer than {prop['maxLength']}"] = {**good, name: "a" * (prop["maxLength"] + 1)}
        if kind == "integer":
            if "minimum" in prop:
                out[f"{name} under {prop['minimum']}"] = {**good, name: prop["minimum"] - 1}
            if "maximum" in prop:
                out[f"{name} over {prop['maximum']}"] = {**good, name: prop["maximum"] + 1}
        if kind == "number":
            if "minimum" in prop:
                out[f"{name} just under {prop['minimum']}"] = {**good, name: past(prop["minimum"], -1)}
            if "maximum" in prop:
                out[f"{name} just over {prop['maximum']}"] = {**good, name: past(prop["maximum"], 1)}
        if kind in ("number", "integer"):
            out[f"{name} NaN"] = {**good, name: math.nan}
        if kind == "string" and "pattern" in prop:
            value = final_newline(contract, prop, good[name] if name in good else valid_value(contract, prop))
            if value is not None:
                out[f"{name} with a final newline"] = {**good, name: value}
    return out


def zero_fractions(contract: Contract, schema: dict) -> dict[str, object]:
    """Valid bodies with each integer written with a zero fraction (`1.0`),
    named for it. JSON Schema counts that an integer, so every service must
    accept it (ADR 0008, revised 2026-12-22)."""
    root = contract.target(schema)
    good = valid_value(contract, schema)
    out: dict[str, object] = {}
    for name, prop in root.get("properties", {}).items():
        if contract.target(prop).get("type") == "integer":
            value = float(good[name] if name in good else valid_value(contract, prop))
            out[f"{name} written {value!r}"] = {**good, name: value}
    return out


def past(bound, direction: int) -> float:
    """The nearest double past a number's bound: under it for -1, over it for 1."""
    return math.nextafter(bound, math.inf * direction)


def ecma_search(pattern: str, value: str) -> bool:
    """Whether a contract's pattern matches a value as ECMA-262 reads it,
    which is what the contract means (ADR 0008): searched, not anchored, with
    `$` matching only at the very end. Python's `re`, and so the suite's own
    validator, lets `$` match before a final newline too; `\\Z` doesn't, so
    each `$` outside a character class is read as `\\Z`."""
    out, in_class, i = [], False, 0
    while i < len(pattern):
        c = pattern[i]
        if c == "\\":
            out.append(pattern[i:i + 2])
            i += 2
            continue
        if in_class:
            in_class = c != "]"
        elif c == "[":
            in_class = True
        elif c == "$":
            c = r"\Z"
        out.append(c)
        i += 1
    return re.search("".join(out), value) is not None


def final_newline(contract: Contract, schema: dict, value) -> str | None:
    """A valid string with a final newline added, which its pattern refuses
    in ECMA-262; None for a schema with no pattern, or one that allows it.
    Python's `re`, its `jsonschema` package and Oracle's `regexp_like` let `$`
    match before a final newline, so each accepts `"game-a\\n"` against
    `^[a-z0-9-]{1,32}$` (ADR 0008, revised 2026-12-22). The value must keep the
    rest of its schema, so only the pattern breaks."""
    rules = contract.target(schema)
    if rules.get("type") != "string" or "pattern" not in rules:
        return None
    value = str(value)
    if not ecma_search(rules["pattern"], value):
        raise ValueError(f"{value!r}, a valid value, doesn't match its pattern {rules['pattern']!r}")
    broken = value + "\n"
    if ecma_search(rules["pattern"], broken):
        return None
    if not validator(_without(contract, schema, "pattern")).is_valid(broken):
        raise ValueError(f"{broken!r} breaks more than its pattern {rules['pattern']!r}")
    return broken


def _without(contract: Contract, schema: dict, rule: str) -> dict:
    """The parameter's schema with one rule taken out, still able to follow
    $refs into contract.json."""
    rules = {k: v for k, v in contract.target(schema).items() if k != rule}
    return {"$defs": contract.shapes.get("$defs", {}), **rules}


def broken_params(contract: Contract, param: Param) -> dict[str, str]:
    """Values that break a string path parameter's schema, one rule each, named
    for the rule. Each breaks the schema, keeps the rest of it, and is sent as
    is: no character in it needs quoting."""
    rules = contract.target(param.schema)
    if rules.get("type") != "string":
        raise ValueError(f"the suite can't break a path parameter of type {rules.get('type')}: {param.name}")
    ex = str(param.example)
    out: dict[str, tuple[str, str]] = {}   # name -> (value, the rule it breaks)
    if "pattern" in rules:
        for value in (ex.upper(), ex + "_x", "_" + ex, ex + "~x"):
            if not validator(_without(contract, param.schema, "pattern")).is_valid(value):
                continue
            if not validator(param.schema).is_valid(value):
                out["pattern broken: " + value] = (value, "pattern")
                break
        else:
            raise ValueError(f"the suite can't break {param.name}'s pattern {rules['pattern']!r}")
    if "maxLength" in rules:
        n = rules["maxLength"] + 1
        value = (ex * (n // max(len(ex), 1) + 1))[:n]
        out[f"longer than {rules['maxLength']}"] = (value, "maxLength")
    if rules.get("minLength", 0) > 1:   # an empty segment would be another path
        value = ex[: rules["minLength"] - 1]
        out[f"shorter than {rules['minLength']}"] = (value, "minLength")
    for value in rules.get("not", {}).get("enum", []):
        out[f"reserved: {value}"] = (str(value), "not")
    for name, (value, rule) in out.items():
        assert not validator(param.schema).is_valid(value), f"{param.name} {name}: {value!r} keeps the schema"
        assert validator(_without(contract, param.schema, rule)).is_valid(value), \
            f"{param.name} {name}: {value!r} breaks more than {rule}"
        assert quote(value, safe="") == value, f"{param.name} {name}: {value!r} needs quoting"
    return {name: value for name, (value, _) in out.items()}


def wire(value) -> str:
    """A value as a query string carries it: JSON's spelling for true and false,
    and the shortest repr that reads back as the same double."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return repr(value) if isinstance(value, float) else str(value)


def query_bounds(contract: Contract, param: Param) -> dict[str, str]:
    """A number or integer query parameter's bounds, each a valid value: so a
    service that writes `<` for `<=` refuses one."""
    rules = contract.target(param.schema)
    if rules.get("type") not in ("number", "integer"):
        return {}
    return {f"at its {bound}": wire(rules[bound]) for bound in ("minimum", "maximum") if bound in rules}


def query_zero_fraction(contract: Contract, param: Param) -> dict[str, str]:
    """An integer query parameter's example written with a zero fraction
    (`100.0`), a valid value: JSON Schema counts it an integer, so every
    service must accept it (ADR 0008, revised 2026-12-22)."""
    if contract.target(param.schema).get("type") != "integer":
        return {}
    return {"written with a zero fraction": wire(float(param.example))}


def lenient_spellings(contract: Contract, param: Param) -> dict[str, str]:
    """A number or integer query parameter's value spelled as JSON doesn't
    write a number, but a lenient parser reads one (Rust's `parse::<f64>()`,
    Python's float(), JavaScript's Number()): with a plus sign, a leading
    zero, no digit after the point, or none before it. Each is kept only when
    that reading is a valid value, so a service that answers 400 refuses the
    spelling itself, by the JSON grammar, as every language must (ADR 0008,
    revised 2026-12-23)."""
    if contract.target(param.schema).get("type") not in ("number", "integer"):
        return {}
    text = wire(param.example)
    sign, digits = ("-", text[1:]) if text.startswith("-") else ("", text)
    spellings = {
        "with a plus sign": "+" + digits,
        "with a leading zero": sign + "0" + digits,
        "with no digit after the point": sign + str(int(abs(float(text)))) + ".",
        "with no digit before the point": sign + ".5",
    }
    good = validator(param.schema)
    return {name: value for name, value in spellings.items() if good.is_valid(float(value))}


def broken_query(contract: Contract, param: Param) -> dict[str, str]:
    """Values that break a query parameter's schema, one rule each, named for
    the rule, as the query string carries them. A query value is text, so the
    rule each breaks is checked on the value the service reads it as: a number
    for a number, an integer for an integer. A number or an integer is also
    sent `NaN`, which Rust's and Python's float parsers read, and spellings
    JSON doesn't write (lenient_spellings()); a string with a pattern, its
    example with a final newline (final_newline())."""
    rules = contract.target(param.schema)
    kind = rules.get("type")
    ex = param.example
    out: dict[str, tuple[object, str]] = {}   # name -> (the value read, the rule it breaks)
    if kind in ("number", "integer"):
        out["not a number"] = ("text", "type")
        out["written NaN"] = ("NaN", "type")
        for name, spelling in lenient_spellings(contract, param).items():
            out[name] = (spelling, "type")
        if kind == "integer":
            out["not an integer"] = (f"{ex}.5", "type")
        for bound, direction in (("minimum", -1), ("maximum", 1)):
            if bound in rules:
                value = rules[bound] + direction if kind == "integer" else past(rules[bound], direction)
                out[f"past its {bound}"] = (value, bound)
    elif kind == "boolean":
        out["not a boolean"] = ("maybe", "type")
    elif kind == "string":
        ex = str(ex)
        if "maxLength" in rules:
            n = rules["maxLength"] + 1
            out[f"longer than {rules['maxLength']}"] = ((ex * (n // max(len(ex), 1) + 1))[:n], "maxLength")
        if rules.get("minLength", 0) > 0:
            out[f"shorter than {rules['minLength']}"] = (ex[: rules["minLength"] - 1], "minLength")
        if rules.get("format") == "date-time":
            out["not a date-time"] = ("yesterday", "format")
            if "T" in ex:
                out["a date with no time"] = (ex.split("T")[0], "format")
                stamp = re.sub(r"(Z|[+-]\d\d:\d\d)$", "", ex, flags=re.IGNORECASE)
                if stamp != ex:
                    out["a time with no offset"] = (stamp, "format")
        if "pattern" in rules:
            loose = validator(_without(contract, param.schema, "pattern"))
            strict = validator(param.schema)
            mid = len(ex) // 2
            for value in ("~" + ex, ex + "~", ex[:mid] + "~" + ex[mid:], " " + ex, ex + " ", "_" + ex, ex.upper()):
                if loose.is_valid(value) and not strict.is_valid(value):
                    out["outside its pattern"] = (value, "pattern")
                    break
            else:
                raise ValueError(f"the suite can't break {param.name}'s pattern {rules['pattern']!r}")
    else:
        raise ValueError(f"the suite can't break a query parameter of type {kind}: {param.name}")
    for name, (value, rule) in out.items():
        assert not validator(param.schema).is_valid(value), f"{param.name} {name}: {value!r} keeps the schema"
        assert validator(_without(contract, param.schema, rule)).is_valid(value), \
            f"{param.name} {name}: {value!r} breaks more than {rule}"
    broken = {name: wire(value) for name, (value, _) in out.items()}
    # Not checked above: the suite's validator, Python's jsonschema, accepts it.
    newline = final_newline(contract, param.schema, ex) if kind == "string" else None
    if newline is not None:
        broken["with a final newline"] = newline
    return broken


def absent_param(contract: Contract, param: Param) -> str:
    """A valid value for a string path parameter that names nothing: random,
    so no row has it."""
    rules = contract.target(param.schema)
    value = ("conformance-absent-" + secrets.token_hex(8))[: rules.get("maxLength", 64)].rstrip("-")
    if not validator(param.schema).is_valid(value):
        raise ValueError(f"the suite can't build an absent {param.name}: {value!r} breaks its schema")
    return value
