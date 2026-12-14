# ADR 0012: The repository's layout

**Status:** Accepted (2026-12-11). Proposed the same day. **Revised 2026-12-14** (proposed and accepted the same day): where the deployer lives (#92). **Revised again 2026-12-14** (proposed and accepted the same day): the VM's setup scripts live in `infra/` (#126).
**Spike:** none. Folders move with `git mv`, and CI's path filters are a standard GitHub Actions feature, so nothing here is risky to try in place.

## Context

Phase 1 adds the first code to this repository: the gateway in Rust, Keycloak's configuration, `whoami` in Go, whoami's contract, migrations, the migration runner, Terraform and the deploy files. Each needs a home before Stage 1 starts (#81). The layout should let CI build and test only what a change touches.

v1 split its services into separate repositories, joined as git submodules. A change across services meant a PR in each repository, then a commit in the parent to move each submodule's pointer. Of the parent repository's 671 commits, 91 did nothing but move pointers (counted 2026-12-11). Cross-service refactors were one of v1's main costs (plan, "Why Phase 0 exists").

The spikes already used the shapes this ADR adopts: S1 and S2 kept migrations in one folder per schema plus `_admin`, and S4 kept one contract with a folder per language beside it.

## Decision

**One repository holds everything.** A contract change and every service it touches go in one PR, so ADR 0008's breaking-change check sees them together.

**The top-level folders:**

| Folder | Holds |
|---|---|
| `contracts/` | Each service's API: `contract.json` (JSON Schema 2020-12) and `openapi.yaml`, in `contracts/<service>/` (ADR 0008) |
| `services/` | One folder per container image: `gateway` (Rust), `keycloak` (its configuration and pinned version), `whoami` (Go). Each holds its Dockerfile, its code and its committed generated types |
| `libs/` | A shared helper package per language, `libs/<language>/` (ADR 0008), once a second service in that language needs one |
| `migrations/` | One folder per schema, applied as that schema's owner, plus `_admin` (ADR 0003): `migrations/_admin/`, `migrations/svc_whoami/` |
| `tools/` | Tools that run in CI or the deploy, not as services: the migration runner (#83), the contract generators and the check that committed generated code is current |
| `infra/` | Terraform (#89), and the VM's setup scripts (#126): `infra/host/` runs on the VM, `infra/client/` on an admin's Mac (revision 2026-12-14) |
| `deploy/` | What production runs from: its compose file, the deployer's settings, and the public key that verifies releases (ADR 0011) |
| `compose.yaml` | The local stack (#84), at the root so `docker compose up` works there |
| `docs/`, `spikes/`, `.github/` | As now |

**Migrations live in their own tree, not in each service.**
- ADR 0003 applies them as a deploy step of their own, before any service starts.
- The admin folder belongs to no service.
- #16's check (fail a PR that edits a migration already on `main`) covers a single tree.

**How CI builds only what changed:**
- A change under `services/<name>/` rebuilds and tests that image.
- A change under `contracts/<service>/` rebuilds the services that use that contract. A change under `libs/<language>/` rebuilds that language's services.
- A change under `migrations/` runs the migration checks. A change under `infra/` runs Terraform's checks and shellcheck.
- Each image builds with its own folder as the Docker build context. `contracts/` and `libs/` are added as named build contexts, so an image's build sees only what it declares.

**Folder names:** lowercase, with hyphens. Schema folders keep the schema's name (`svc_whoami`), so each folder says which schema it changes.

## Consequences

- **A service's tables live away from its code.** Changing both is one PR, across two folders.
- **CI's path filters must list each image's inputs.** An input left off the list means a change that doesn't rebuild the image. The release workflow (#91) can rebuild everything on a change to its own workflow file, as a backstop.
- **Each folder has a short README** saying what belongs in it, since git doesn't keep empty folders. The root `README.md` shows the tree.
- **Access is all or nothing.** Anyone who can read one service can read all of them; a single private repository already works that way.

## Alternatives considered

- **A repository per service, joined by submodules,** as in v1. Each cross-service change costs several PRs and a pointer commit, and the contract check can't see every consumer at once.
- **A repository per service, with no parent.** Contracts would need publishing as packages, with versions, before any service could use a change.
- **Migrations inside each service,** in `services/<name>/migrations/`. Keeps a service's tables beside its code, but the admin folder has no service to live in, and the runner would gather folders from across the tree.
- **A folder per language** (`go/`, `rust/`), as S4 had. Fits one contract with one example per language, but a service is the unit that builds, deploys and owns a schema.

## Open for Phase 1

- **Where the deployer lives** (#92): in `services/` if it's our own, or only settings in `deploy/` if it's an existing tool. *Decided (revision 2026-12-14, ADR 0011):* in `deploy/`. It's our own, but a script on the VM rather than a service with an image, and the signed release record is built from `deploy/`.
- **The CI workflows' paths** for each image, written with Stage 1's CI (#82).
