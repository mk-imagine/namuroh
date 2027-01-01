# namuroh

v2 of namuroh.com: a personal site, and services in several languages behind one gateway, with single sign-on through Keycloak and Oracle Autonomous Database, one schema per service.

## Status

- **Phase 0, the spikes, is done.** Each spike ended in one or more ADRs.
- **Phase 1, the walking skeleton, is done** apart from one cost check (#78). A merge to `main` reaches production with no manual step, and the platform's backups, restore drill and alarms run there.
- **Phase 2 is under way** ([the plan](docs/PHASE_2_PLAN.md)):
  - **Done:** the decisions and spikes before it; the single-page app, with sign-in and an admin area; TypeScript's first service, its content edited in the admin area and pre-rendered when published.
  - **Under way:** Rust's first service, quake watch: its scheduled fetch of outside data and its public list are built ([ADRs 0021](docs/adr/0021-outbound-fetches.md), [0022](docs/adr/0022-quake-watch-service.md)); its screen and signed-in places come next.
  - **Also under way:** Python's first service, the lottery calculator: its rules, their odds and what a play returns on average are public through the API, and on its screen, `/lottery`, with a curve of the return over the jackpot ([ADR 0025](docs/adr/0025-lottery-calculator.md), [ADR 0026](docs/adr/0026-lottery-screen.md)).
  - **Next:** Python's second service; the blog last.
- **Work** is tracked in GitHub issues, by milestone (`Phase 2`, `Later`).

## Documents

| What | Where |
|---|---|
| Plans | [Phase 0, the spikes](docs/PHASE_0_SPIKES.md); [Phase 1, the walking skeleton](docs/PHASE_1_SKELETON.md); [Phase 2, the personal site and a service in each language](docs/PHASE_2_PLAN.md) |
| Decisions | [`docs/adr/`](docs/adr/README.md), ADRs 0001–0023 |
| Running production | [`deploy/README.md`](deploy/README.md): the deployer, rolling back, backups, the restore drill, Keycloak's checks and console. [`infra/README.md`](infra/README.md): the infrastructure, the VM's setup, rebuilding it, admin access |
| Tools | [`tools/README.md`](tools/README.md) |
| Reporting a vulnerability | [`SECURITY.md`](SECURITY.md) |
| Changes | each PR follows [the PR template](.github/pull_request_template.md), which a required check enforces |

## How it runs

**Production** is one Always Free Arm VM in Oracle Cloud ([ADR 0001](docs/adr/0001-database-version-and-connection-mode.md)), running everything in containers:
- **a reverse proxy** for HTTPS, which sends the API's paths to the gateway and everything else to the app ([ADRs 0014](docs/adr/0014-domain-dns-and-certificates.md), [0017](docs/adr/0017-front-door-and-admin-access.md), [0018](docs/adr/0018-single-page-app-and-serving.md));
- **the single-page app,** its files and pre-rendered pages served as static files, and a renderer that writes a page's file when it's published ([ADRs 0018](docs/adr/0018-single-page-app-and-serving.md), [0019](docs/adr/0019-pre-rendering-published-pages.md));
- **the gateway,** which signs users in, holds their sessions, and calls each service with a token for that service alone ([ADR 0006](docs/adr/0006-gateway-responsibilities.md));
- **Keycloak** for sign-in, its realm applied from a file at each deploy ([ADR 0004](docs/adr/0004-sign-in-provider.md));
- **the services,** each with its own contract, schema, database users and session cap ([ADRs 0002](docs/adr/0002-database-access-per-language.md), [0007](docs/adr/0007-per-service-auth-checklist.md), [0008](docs/adr/0008-contracts-and-generated-types.md), [0010](docs/adr/0010-connection-budget.md)).

**Beside the VM:** Oracle Autonomous Database with a nightly backup and a monthly restore drill ([ADR 0009](docs/adr/0009-backups-and-restore-drills.md)), OCI Vault for secrets ([ADR 0013](docs/adr/0013-production-secrets.md)), and alarms that email on every failure ([ADR 0015](docs/adr/0015-alert-channel.md)).

**How a change reaches production** ([ADR 0011](docs/adr/0011-ci-and-releases.md)):
1. A merge to `main` builds each changed image, pushes it by digest, and signs it and a release record with cosign.
2. The deployer on the VM polls for a new record. It verifies the signatures, runs the migrations and Keycloak's steps, and restarts what changed.

## Stack

Each table lists what the repository uses today. *Planned* marks what [the Phase 2 plan](docs/PHASE_2_PLAN.md) or an ADR decided but nothing on `main` uses yet.

### Languages

| Language | Its role |
|---|---|
| Rust | the gateway, and a service that needs a small, fast binary and a scheduled job of its own ([ADR 0021](docs/adr/0021-outbound-fetches.md)) |
| Go | the platform's reference service, which the drill and the conformance suite check against |
| TypeScript | the browser app, its renderer, and a service |
| Python | a service; and the tooling: the migration runner, the conformance suite, the contract checks, the browser tests, the restore drill |
| SQL and PL/SQL | the migrations, and the backup job inside the database |
| Bash | the deployer, the release scripts, the VM's setup |
| HCL | the infrastructure, as Terraform |

### Web front end and build

| Item | What it does |
|---|---|
| Preact | the single-page app's components ([ADR 0018](docs/adr/0018-single-page-app-and-serving.md)) |
| preact-iso | routing, and hydrating a pre-rendered page in place |
| preact-render-to-string | renders a published page to complete HTML with the app's own components ([ADR 0019](docs/adr/0019-pre-rendering-published-pages.md)) |
| marked | turns Markdown into HTML, in the browser and the renderer alike |
| Vite, with `@preact/preset-vite` | builds and bundles the app |
| TypeScript's compiler (`tsc`) | type-checks the app, the renderer and the services against the contracts' generated types |
| Node.js | runs the build, the renderer and TypeScript services |
| npm | installs from lockfiles only (`npm ci`), with install scripts off |

### Edge, proxy and TLS

| Item | What it does |
|---|---|
| Caddy | the public reverse proxy: HTTPS, HSTS and security headers, routing to the gateway or the app. A second Caddy serves the app's static files ([ADR 0017](docs/adr/0017-front-door-and-admin-access.md)), and each service that fetches outside data asks its source through a small one of its own ([ADR 0021](docs/adr/0021-outbound-fetches.md)) |
| caddy-ratelimit, built in with xcaddy | rate limits at the edge |
| Let's Encrypt | the site's certificates, which Caddy gets and renews; a CAA record allows no other CA ([ADR 0014](docs/adr/0014-domain-dns-and-certificates.md)) |
| Dynadot | the domain's registrar and DNS, its few records kept in ADR 0014 |
| WireGuard | admin access to the VM; no public SSH ([ADR 0017](docs/adr/0017-front-door-and-admin-access.md)) |
| iptables | the VM's firewall, which also keeps every container off the cloud metadata endpoint ([ADR 0013](docs/adr/0013-production-secrets.md)) |

### Identity and sign-in

| Item | What it does |
|---|---|
| Keycloak | the identity provider: users, groups, OpenID Connect sign-in, a token per service audience ([ADRs 0004](docs/adr/0004-sign-in-provider.md), [0005](docs/adr/0005-token-contents.md)) |
| keycloak-config-cli | applies the realm from a file in the repository at each deploy, so the console can't drift it |
| Oracle JDBC driver | Keycloak's connection to Oracle, fetched from Maven Central by checksum ([ADR 0016](docs/adr/0016-dependency-updates.md)) |
| Redis | the gateway's sessions |
| openidconnect (Rust) | the gateway's OpenID Connect client ([ADR 0006](docs/adr/0006-gateway-responsibilities.md)) |
| jsonwebtoken (Rust) | checks back-channel logout tokens; planned: Rust services' access tokens |
| golang-jwt, keyfunc and jwkset (Go) | access-token checks against Keycloak's published keys ([ADR 0007](docs/adr/0007-per-service-auth-checklist.md)) |
| jose (TypeScript) | access-token checks, with a key cache of its own |
| PyJWT and cryptography (Python) | the conformance suite's real and forged tokens; planned: Python services' token checks |
| *Planned:* LinkedIn, through Keycloak's identity brokering | a second way to sign in (#214) |

### Database and migrations

| Item | What it does |
|---|---|
| Oracle Autonomous Database (Always Free) | all production data, one schema per service, over TLS with an IP allow list ([ADR 0001](docs/adr/0001-database-version-and-connection-mode.md)) |
| Oracle Database Free, in a container | the same release, locally and in CI, created and thrown away per run |
| go-ora (Go) | Go's pure-Go driver ([ADR 0002](docs/adr/0002-database-access-per-language.md)) |
| node-oracledb, thin mode (TypeScript) | Node's driver, with no Oracle client libraries |
| python-oracledb, thin mode (Python) | Python services' driver, on its asyncio API; the migration runner's and the drill's too |
| Oracle's `oracledb` crate (Rust) | Rust services' pure-Rust driver, a beta pinned exactly |
| The migration runner (`tools/migrate/`) | the repository's own: forward-only SQL, one statement per file, each schema's history checksummed, one run at a time ([ADR 0003](docs/adr/0003-migrations.md)) |
| The session budget check | CI adds up every database user's session cap against the database's limit ([ADR 0010](docs/adr/0010-connection-budget.md)) |

### Secrets

| Item | What it does |
|---|---|
| OCI Vault | every production credential, read by the VM's own identity, so no Vault credential is stored anywhere ([ADR 0013](docs/adr/0013-production-secrets.md)) |
| Compose secrets, as files in memory | the deployer hands each container only its own secrets, as read-only files (`<NAME>_FILE`) |
| GitHub environment secrets | the release signing key, usable from `main` alone ([ADR 0011](docs/adr/0011-ci-and-releases.md)) |
| `.env` and `.env.d/` (local only) | random passwords the local stack makes for itself, gitignored |

### Hosting and infrastructure as code

| Item | What it does |
|---|---|
| Oracle Cloud Infrastructure, Always Free | the VM (Arm, Ampere A1), its block volume for data, the network, the database, Vault, Object Storage and monitoring, at no cost ([ADR 0001](docs/adr/0001-database-version-and-connection-mode.md)) |
| Ubuntu | the VM's operating system |
| Terraform, with the `oracle/oci` provider | defines all of the infrastructure in `infra/` |
| OCI Resource Manager | runs the Terraform stack and keeps its state |
| OCI IAM | compartments, dynamic groups and policies naming exactly what each identity may read |
| Shell scripts over SSH | the VM's setup, re-runnable, in `infra/host/` |

### Containers and orchestration

| Item | What it does |
|---|---|
| Docker Engine | runs every program, in production, in CI and on development machines |
| Docker Compose | the local stack (`compose.yaml`), and production's, from the release record (`deploy/release/compose.yaml`) |
| Docker Buildx | multi-stage builds: tests, code generation and the runtime image from one Dockerfile |
| Distroless, slim and Alpine base images | small runtime images, each pinned by digest |
| systemd timers | run the deployer, the backups' check, the restore drill and the database keep-alive on the VM |

### Release, signing and supply chain

| Item | What it does |
|---|---|
| GitHub Container Registry | holds the released images; deploys name them by digest only ([ADR 0011](docs/adr/0011-ci-and-releases.md)) |
| cosign | signs each image and the release record with a key, bound to `main`, kept off the public transparency log |
| crane | resolves tags to digests, and writes and reads the release record |
| The deployer (`deploy/deployer/`) | the repository's own: verifies a signed record, then migrates and deploys it, or rolls back to an earlier one |
| Pinning | images by digest, GitHub Actions by commit, Python requirements by hash (pip-compile), npm, Cargo and Go by lockfile, Keycloak's driver by checksum |
| Dependabot | monthly updates, each ecosystem's minor and patch ones grouped; a CI check keeps every manifest covered ([ADR 0016](docs/adr/0016-dependency-updates.md)) |
| A workflow of the repository's own | moves Keycloak's Oracle driver to the version a new Keycloak names, on Dependabot's PR |

### CI and code checks

| Item | What it does |
|---|---|
| GitHub Actions, on Arm runners | runs each check a PR's changed paths need, and one required job that passes only if all of them did ([ADR 0011](docs/adr/0011-ci-and-releases.md)) |
| The PR-text check | holds each PR's title and body to the template |
| rustfmt and Clippy | Rust's formatting and lints |
| gofmt, go vet and exhaustruct | Go's formatting and checks; exhaustruct fails a contract type built with a field missing |
| shellcheck | lints the deployer's, the release's and the VM's scripts |
| `terraform fmt` and `validate` | check the stack with the version Resource Manager runs |
| GitHub code security | CodeQL code scanning (default setup), secret scanning with push protection, Dependabot alerts and security updates, and private vulnerability reporting ([SECURITY.md](SECURITY.md)) |

### Monitoring and alarms

| Item | What it does |
|---|---|
| OCI Monitoring | holds the metrics the platform's jobs post each time they run: backup age, sessions, deploys, the drill, Keycloak's health, the age of fetched outside data ([ADR 0015](docs/adr/0015-alert-channel.md)) |
| OCI Monitoring alarms | one per failure, defined in Terraform, each saying what's wrong and what to do |
| OCI Events | forward Oracle's own warnings about the free database |
| OCI Notifications | the one alert channel, by email |
| OCI Budgets | warn if spending, actual or forecast, ever starts |
| OCI CLI, in a container | posts the VM's metrics and runs the drill's cloud steps |
| Keycloak's health and metrics endpoints | Docker's healthcheck and the VM's hourly check read them, for Keycloak's liveness and memory |

### Backups and restore drills

| Item | What it does |
|---|---|
| Oracle Data Pump | a nightly export of every schema, encrypted and compressed, as of one moment ([ADR 0009](docs/adr/0009-backups-and-restore-drills.md)) |
| Oracle Scheduler and DBMS_CLOUD | run the export inside the database, and write it to Object Storage |
| OCI Object Storage | keeps the dumps, with a lifecycle rule for their age |
| The backups' check | hourly, outside the database: alarms if the newest dump is late |
| The restore drill | monthly: a fresh database, the newest dump restored, checked against its fingerprint and signed into through Keycloak, then deleted |

### Testing

| Item | What it does |
|---|---|
| `cargo test`, `go test` (with the race detector), `node --test`, pytest, unittest | each language's unit tests, run inside its image's build |
| Database tests | each service and the runner against Oracle Free, with the migrations applied |
| The conformance suite (pytest, PyJWT, jsonschema) | runs every service against its contract and the per-service auth checklist ([ADRs 0007](docs/adr/0007-per-service-auth-checklist.md), [0008](docs/adr/0008-contracts-and-generated-types.md)) |
| Keycloak's tests | Keycloak from an empty database, its claims, and each upgrade from the previous version |
| Playwright (Python), with Chromium | browser tests against the whole local stack: sign-in, the app, the admin area, sign-out |
| Deployer and release tests | sign, verify and deploy against a throwaway registry, with stand-ins for the cloud CLI |
| Mutation checks | by hand: a fault put in on purpose must fail a test, each one recorded in its ADR or README |

### Contracts and schema tooling

| Item | What it does |
|---|---|
| JSON Schema 2020-12 | each contract's shapes (`contract.json`), the source of every generated type ([ADR 0008](docs/adr/0008-contracts-and-generated-types.md)) |
| OpenAPI 3.1 | each contract's endpoints (`openapi.yaml`), pointing at those shapes |
| openapi-spec-validator and jsonschema (Python) | validate both files in CI |
| The contracts check (`tools/contracts/`) | fails a PR whose contract is invalid, or whose generated code or generator pins are out of date |
| go-jsonschema | Go's types from the contract |
| json-schema-to-typescript | TypeScript's types from the contract |
| Ajv, with ajv-formats | TypeScript services check each request against the contract at runtime |
| typify, and the `jsonschema` crate | Rust's types from the contract, and Rust services' runtime checks |
| datamodel-code-generator, emitting msgspec, and jsonschema-rs | Python's types from the contract, and Python services' runtime checks |

### Planned elsewhere

| Item | What it does |
|---|---|
| *Planned:* OCI Email Delivery, or an SMTP relay | sending invites, and Keycloak's own mail, chosen by a setting (the Phase 2 plan's Stage 0) |

## Layout

One repository holds everything ([ADR 0012](docs/adr/0012-repository-layout.md)):

```
contracts/     each service's API: contract.json and openapi.yaml
services/      one folder per container image
libs/          a shared helper package per language, once needed
migrations/    one folder per schema, plus _admin
tools/         the migration runner, contract and conformance checks, browser tests, release tools
infra/         Terraform, and the VM's setup scripts
deploy/        production's compose file, the deployer, the release public key
compose.yaml   the local stack
docs/          plans and decisions
spikes/        spikes' notes and code
.github/       CI, Dependabot, the PR template and its check
```

## Running it locally

```sh
tools/stack.sh up      # from empty: Oracle Free, the migrations, Keycloak and its realm, every service, the app, the gateway and the proxy
tools/stack.sh down    # stop it and delete everything it held
```

- **It needs only Docker,** and runs the same on any machine and in CI.
- **`up` writes random passwords** to `.env` (gitignored) the first time, and each as a file in `.env.d/`, which containers read as production's do ([ADR 0013](docs/adr/0013-production-secrets.md)).
- **The site answers inside the stack's network,** behind Caddy with a local certificate: the app at `/`, the services at `/api/{service}/`. The browser tests (`tools/browser/`) sign in through it.
- **Keycloak's local realm** holds test users and its admin console is reachable from the host: see [`services/keycloak/README.md`](services/keycloak/README.md).
- **Each service, tool and check** runs on its own too, as its README and CI's jobs (`.github/workflows/ci.yaml`) show.

## Rules

- Everything runs in Docker; nothing is installed on the host.
- No production credential is on the agent server, and the agent server is on no production allow list ([ADR 0001](docs/adr/0001-database-version-and-connection-mode.md)).
- Changes go through a pull request to `main`; the PR template says what each one needs.
