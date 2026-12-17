# contracts

Each service's API, in `contracts/<service>/`: `contract.json` (the shapes, JSON Schema 2020-12) and `openapi.yaml` (the endpoints). Services generate their types from these at build time (ADR 0008), and so does the app (`services/app/`) for each contract it calls, as a named build context, `contract-<service>`, without committing them (ADR 0018); a change to a contract rebuilds the app too. Layout: ADR 0012.

## Changing a contract

1. Edit `contract.json`, `openapi.yaml`, or both.
2. Regenerate the committed types: `tools/contracts/check.sh --write`.
3. Commit the contract, the regenerated types, and the code that uses them, in one PR.

CI's `contracts` job runs `tools/contracts/check.sh`, which fails on an invalid contract, or on committed types that differ from what the contract generates now.

**Compatibility** (ADR 0008): schemas stay open, with no `additionalProperties: false`, and readers ignore fields they don't know. Adding an optional field is the one compatible change; any other change is breaking, and is meant to fail a build.
