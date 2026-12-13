"""Reads a service's contract (ADR 0008): its operations from openapi.yaml, and
its shapes from contract.json. Builds a valid body for each request schema,
and bodies that break it, one rule at a time."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker

METHODS = ("get", "put", "post", "patch", "delete")


@dataclass
class Operation:
    method: str
    path: str
    request: dict | None      # the request body's schema, when it takes one
    responses: dict           # status -> schema, for those with a JSON body
    secured: bool

    @property
    def name(self) -> str:
        return f"{self.method.upper()} {self.path}"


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
            if "{" in path:
                raise ValueError(f"{path}: templated paths need example values, which the suite doesn't have yet")
            for method in METHODS:
                op = item.get(method)
                if op is None:
                    continue
                request = None
                if "requestBody" in op:
                    body = self.resolve(op["requestBody"])
                    request = self.resolve(body["content"]["application/json"]["schema"])
                responses = {}
                for status, resp in op.get("responses", {}).items():
                    resp = self.resolve(resp)
                    content = resp.get("content", {}).get("application/json")
                    if content:
                        responses[int(status)] = self.resolve(content["schema"])
                out.append(Operation(method, path, request, responses,
                                     secured=bool(op.get("security", default_security))))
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
    """The smallest value that satisfies the schema."""
    schema = contract.target(schema)
    kind = schema.get("type")
    if kind == "object":
        return {name: valid_value(contract, schema["properties"][name]) for name in schema.get("required", [])}
    if kind == "string":
        return "a" * max(schema.get("minLength", 1), 1)
    if kind == "integer":
        return max(schema.get("minimum", 1), 1)
    if kind == "array":
        return [valid_value(contract, schema["items"]) for _ in range(schema.get("minItems", 0))]
    if kind == "boolean":
        return True
    raise ValueError(f"the suite can't build a value for {schema}")


def broken_bodies(contract: Contract, schema: dict) -> dict[str, object]:
    """Bodies that break the schema, one rule each, named for the rule."""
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
    return out
