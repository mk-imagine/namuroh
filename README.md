# namuroh

v2 of namuroh.com: the owner's personal site, and services in several languages behind one gateway, with single sign-on through Keycloak and Oracle Autonomous Database, one schema per service.

**Status:**
- **Phase 1, the walking skeleton, is done** apart from one cost check on 2026-12-21 (#78). Production runs the whole platform end to end with one small service, `whoami`.
- **Phase 2 is next:** the personal site first, then a small service in each other language. See [the Phase 2 plan](docs/PHASE_2_PLAN.md).

## Documents

- **Plans:**
  - [Phase 0, the spikes](docs/PHASE_0_SPIKES.md);
  - [Phase 1, the walking skeleton](docs/PHASE_1_SKELETON.md);
  - [Phase 2, the personal site and a service in each language](docs/PHASE_2_PLAN.md).
- **Decisions:** [`docs/adr/`](docs/adr/README.md), ADRs 0001–0017.
- **Running production:** [`deploy/README.md`](deploy/README.md) and [`infra/README.md`](infra/README.md), covering:
  - the deployer and rolling back;
  - backups, the restore drill and the dump password;
  - Keycloak's checks, keys and console;
  - the VM's setup, rebuilding it, and admin access.
- **Work:** GitHub issues, by milestone (`Phase 2`, `Later`). Each PR follows the PR template, which a required check enforces.

## What runs in production

One Always Free VM in OCI (ADR 0001) runs these containers:

| Container | What it does |
|---|---|
| `proxy` | Caddy: HTTPS for `namuroh.com` and `auth.namuroh.com`, with rate limits; on `namuroh.com`, the gateway's paths to the gateway and the rest to the app (ADRs 0014, 0017, 0018) |
| `app` | TypeScript: the single-page app, Preact built by Vite, its files and published pages' files served by Caddy (ADRs 0018, 0019) |
| `app-render` | TypeScript: the renderer, from the app's build, writing each published page's file as it's published (ADR 0019); reachable from the pages service alone |
| `gateway` | Rust: sign-in, sessions, and the services' APIs under `/api/{service}/`, one exchanged token per service (ADRs 0006, 0018) |
| `redis` | the gateway's sessions |
| `keycloak` | sign-in, with its data in Oracle; its realm is applied from a file by `keycloak-config` (ADR 0004) |
| `whoami` | Go: the platform's canary service (ADRs 0007, 0008, 0010) |
| `pages` | TypeScript: the site's pages, as Markdown in its own schema; published pages are public (Stage 2, ADR 0019) |

Beside the VM:
- **Oracle Autonomous Database,** Always Free, with a nightly backup to Object Storage and a monthly restore drill (ADR 0009);
- **OCI Vault** for secrets (ADR 0013);
- **alarms** that email on every failure (ADR 0015).

**How a change reaches production** (ADR 0011):
1. A merge to `main` builds the changed images and signs a release record with cosign.
2. The deployer on the VM checks for a new release every few minutes. It verifies the record's signature, runs the migrations and Keycloak's steps, and restarts what changed.

Terraform in OCI Resource Manager builds the infrastructure (`infra/`).

## Layout

One repository holds everything ([ADR 0012](docs/adr/0012-repository-layout.md)):

```
contracts/     each service's API: contract.json and openapi.yaml
services/      one folder per container image: app, gateway, keycloak, keycloak-config, pages, proxy, redis, whoami
libs/          a shared helper package per language, once needed
migrations/    one folder per schema, plus _admin
tools/         the migration runner, contract and conformance checks, browser tests, release tools
infra/         Terraform, and the VM's setup scripts
deploy/        production's compose file, the deployer, the release public key
compose.yaml   the local stack
docs/          plans and decisions
spikes/        spikes' notes; Phase 0's code is under archive/* tags
.github/       CI, Dependabot, the PR template and its check
```

## The local stack

```sh
tools/stack.sh up      # from empty: Oracle Free, the migrations, Keycloak and its realm, whoami, pages, the app, Caddy, Redis, the gateway, the renderer
tools/stack.sh down    # stop it and delete everything it held
```

- **It needs only Docker,** and runs the same on a laptop, on the agent server and in CI (#84).
- **`up` writes random passwords** to `.env` (gitignored) the first time, and each as a file in `.env.d/`, which containers read as production's do (ADR 0013). It prints the database's port on this machine.
- **The site answers as `namuroh.test`** and `auth.namuroh.test` inside the stack's network, behind Caddy with a local certificate: the app at `/`, the services at `/api/{service}/`. The browser tests (`tools/browser/`) sign in through it. Test users: `alice` (whoami's group), `carol` (no group) and `bob` (admin), their password `KC_LOCAL_TEST_PASSWORD` in `.env`.
- **Keycloak's admin console** is at `http://localhost:8081/admin/` (`services/keycloak/README.md`).

## Rules

- Everything runs in Docker; nothing is installed on the host.
- No production credential is on the agent server, and the agent server is on no production allow list (ADR 0001).
- Changes go through a pull request to `main`; the PR template says what each one needs.
