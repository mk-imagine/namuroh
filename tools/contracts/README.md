# contracts tools

The contracts check (ADR 0008), the same locally and in CI. It needs only Docker.

```sh
tools/contracts/check.sh           # check
tools/contracts/check.sh --write   # regenerate the committed types
tools/contracts/test.sh            # show the check fails on each kind of breakage
```

`check.sh` runs three checks:

1. **Every contract is valid.** `validate.py` checks each `contracts/<service>/contract.json` against JSON Schema 2020-12's meta-schema, including that each `$ref` inside it points at a shape. It checks each `openapi.yaml` with openapi-spec-validator, which also fails a `$ref` to a shape `contract.json` doesn't have. Then `ajv/strict.mjs` compiles each `contract.json`, every shape under `$defs`, with Ajv in strict mode, at the version and settings the TypeScript services use (ADR 0008, rule 3): a schema the Python validator accepts but Ajv refuses, such as an unknown format or a `prefixItems` tuple without `maxItems`, fails here rather than at a TypeScript service's start. Ajv is JavaScript, so this runs in a Node image of its own (`ajv/`, its packages locked in `ajv/package-lock.json`), in the same step.
2. **Every image it builds is pinned by digest** (#41): the validator's, and each service's that generates types. The formatters that shape the generated code come from those images, so a re-pushed tag could change it.
3. **The committed types are current.** A service generates types when its Dockerfile has a `gen-out` stage, which holds the generated files at their committed paths in the service's folder. The check builds that stage from `contracts/<service>`, always rerunning the generator, and compares each file with the committed copy.

`CONTRACTS` and `SERVICES` (absolute paths) point the check at other trees; `test.sh` uses them on broken copies.

## Dependencies

`requirements.in` lists the validator's dependencies, and `requirements.txt` pins them all with hashes. To regenerate it:

```sh
docker run --rm -v "$PWD/tools/contracts:/w" -w /w python:3.14-slim-trixie sh -c 'pip install -q pip-tools &&
  pip-compile -q --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url -o requirements.txt requirements.in'
```
