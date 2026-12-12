# namuroh

v2 of the namuroh.com platform: services in several languages behind one gateway, single sign-on through Keycloak, and Oracle Autonomous Database with one schema per service.

**Status:** Phase 1, a walking skeleton. Start with [the Phase 1 plan](docs/PHASE_1_SKELETON.md). Decisions are in [`docs/adr/`](docs/adr/README.md); Phase 0's spikes are in [`docs/PHASE_0_SPIKES.md`](docs/PHASE_0_SPIKES.md).

## Layout

One repository holds everything ([ADR 0012](docs/adr/0012-repository-layout.md)):

```
contracts/     each service's API: contract.json and openapi.yaml
services/      one folder per container image: gateway, keycloak, whoami
libs/          a shared helper package per language, once needed
migrations/    one folder per schema, plus _admin
tools/         the migration runner, the contract generators and their check
infra/         Terraform
deploy/        production's compose file, the deployer's settings, the release public key
compose.yaml   the local stack
docs/          plans and decisions
spikes/        Phase 0's spikes; their code is under archive/* tags
.github/       CI workflows, the PR template and its check
```

Changes go through a pull request to `main`; the PR template says what each one needs.
