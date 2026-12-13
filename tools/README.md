# tools

Tools that run in CI or the deploy, not as services. Layout: ADR 0012.

- `migrate/`: the migration runner (ADR 0003).
- `contracts/`: the contracts check (ADR 0008), which validates every contract and fails when a service's committed generated types are stale. Each service generates its types in its own Dockerfile.
- `stack.sh`: starts and stops the local stack (`compose.yaml`).
