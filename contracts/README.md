# contracts

Each service's API, in `contracts/<service>/`: `contract.json` (the shapes, JSON Schema 2020-12) and `openapi.yaml` (the endpoints). Services generate their types from these at build time (ADR 0008). Layout: ADR 0012.
