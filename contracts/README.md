# contracts

Each service's API, in `contracts/<service>/`: `contract.json` (the shapes, JSON Schema 2020-12) and `openapi.yaml` (the endpoints). Services generate their types from these at build time (ADR 0008), and so does the app (`services/app/`) for each contract it calls, as a named build context, `contract-<service>`, without committing them (ADR 0018); a change to a contract rebuilds the app too. Layout: ADR 0012.

## Changing a contract

1. Edit `contract.json`, `openapi.yaml`, or both.
2. Regenerate the committed types: `tools/contracts/check.sh --write`.
3. Commit the contract, the regenerated types, and the code that uses them, in one PR.

CI's `contracts` job runs `tools/contracts/check.sh`, which fails on an invalid contract, or on committed types that differ from what the contract generates now.

**Responses.** An operation's `responses` may use any key OpenAPI 3.1 allows: a status (`"404"`), a range (`"4XX"`), or `default`, for every status the others don't name. The conformance suite checks them as OpenAPI defines them (#218): an answer against its status's own response, else its range's, else `default`'s. List a status by number when a check depends on it: the suite expects 400 for a broken path or query parameter, 404 for an absent one, and 412 or 428 for a conditional write only when the operation lists that status itself (`tools/conformance/README.md`).

**Compatibility** (ADR 0008): schemas stay open, with no `additionalProperties: false`, and readers ignore fields they don't know. Adding an optional field is the one compatible change; any other change is breaking, and is meant to fail a build.
