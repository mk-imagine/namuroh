# namuroh

v2 of the namuroh.com platform: services in several languages behind one gateway, single sign-on through Keycloak, and Oracle Autonomous Database with one schema per service.

**Status:** Phase 1, a walking skeleton. Start with [the Phase 1 plan](docs/PHASE_1_SKELETON.md); [the Phase 2 plan](docs/PHASE_2_PLAN.md) comes next. Decisions are in [`docs/adr/`](docs/adr/README.md); Phase 0's spikes are in [`docs/PHASE_0_SPIKES.md`](docs/PHASE_0_SPIKES.md).

## Layout

One repository holds everything ([ADR 0012](docs/adr/0012-repository-layout.md)):

```
contracts/     each service's API: contract.json and openapi.yaml
services/      one folder per container image: gateway, keycloak, whoami
libs/          a shared helper package per language, once needed
migrations/    one folder per schema, plus _admin
tools/         the migration runner, the contract generators and their check
infra/         Terraform, and the VM's setup scripts
deploy/        production's compose file, the deployer's settings, the release public key
compose.yaml   the local stack
docs/          plans and decisions
spikes/        Phase 0's spikes; their code is under archive/* tags
.github/       CI workflows, the PR template and its check
```

## The local stack

```sh
tools/stack.sh up      # from empty: Oracle Free, then the migrations
tools/stack.sh down    # stop it and delete everything it held
```

It needs only Docker, and runs the same on a laptop, on the agent server and in CI (#84). `up` writes random passwords to `.env` (gitignored) the first time, and each as a file in `.env.d/`, which containers read as production's do (ADR 0013); it prints the database's port on this machine. Keycloak, Redis, the gateway and whoami join the stack during Phase 1.

Changes go through a pull request to `main`; the PR template says what each one needs.
