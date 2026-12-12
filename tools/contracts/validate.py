"""Validate every contract under a folder (ADR 0008).

Each contracts/<service>/ holds contract.json, JSON Schema 2020-12 with its
shapes under $defs, and openapi.yaml, OpenAPI 3.1 pointing at them by $ref.
Fails on the first problem in each contract, and reports every contract.
"""

import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from openapi_spec_validator import validate
from openapi_spec_validator.readers import read_from_filename


def local_refs(node, found):
    """Every "#/..." $ref inside a schema."""
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/"):
            found.append(ref)
        for value in node.values():
            local_refs(value, found)
    elif isinstance(node, list):
        for value in node:
            local_refs(value, found)
    return found


def resolves(schema, ref):
    node = schema
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return True


def check(folder: Path) -> str:
    contract = folder / "contract.json"
    openapi = folder / "openapi.yaml"
    for path in (contract, openapi):
        if not path.is_file():
            raise ValueError(f"missing {path.name}")
    schema = json.loads(contract.read_text())
    if schema.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
        raise ValueError("contract.json: $schema must be JSON Schema 2020-12")
    Draft202012Validator.check_schema(schema)
    shapes = schema.get("$defs")
    if not isinstance(shapes, dict) or not shapes:
        raise ValueError("contract.json: no shapes under $defs")
    broken = [r for r in local_refs(schema, []) if not resolves(schema, r)]
    if broken:
        raise ValueError(f"contract.json: $ref to nothing: {', '.join(broken)}")
    spec, base_uri = read_from_filename(str(openapi))
    if not str(spec.get("openapi", "")).startswith("3.1."):
        raise ValueError("openapi.yaml: must be OpenAPI 3.1")
    validate(spec, base_uri=base_uri)
    return f"{len(shapes)} shapes, {len(spec.get('paths') or {})} paths"


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else "/contracts")
    folders = sorted(p for p in root.iterdir() if p.is_dir())
    if not folders:
        print(f"no contracts in {root}", file=sys.stderr)
        return 1
    failed = False
    for folder in folders:
        try:
            print(f"ok      {folder.name}: {check(folder)}")
        except SchemaError as e:
            failed = True
            print(f"INVALID {folder.name}: contract.json: {e.message}, at {e.json_path}")
        except (ValueError, json.JSONDecodeError) as e:
            failed = True
            print(f"INVALID {folder.name}: {str(e).splitlines()[0]}")
        except Exception as e:  # openapi-spec-validator's errors, a $ref to nothing among them
            failed = True
            # A missing $ref target's message goes on to print the whole document.
            message = str(e).splitlines()[0].split(" within {")[0]
            print(f"INVALID {folder.name}: openapi.yaml: {message}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
