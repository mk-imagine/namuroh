# namuroh — Phase 1: The walking skeleton

**Status:** Accepted, 2026-12-11
**Goal:** Run the whole production platform end to end, with one small service on it, before building any features. A merge to `main` reaches production by itself, a user signs in at namuroh.com, the service reads and writes its own table, and every night's data can be restored.

---

## Why a walking skeleton

v1 built features first, and its platform problems surfaced inside feature work, where they cost the most to fix. Phase 0 proved each piece on its own: the database, sign-in, the gateway, contracts, backups and the session budget (ADRs 0001–0010). Phase 1 joins them into one running system, so that every later feature lands on a platform that already deploys, signs in, backs up and alerts.

The skeleton carries one throwaway service, `whoami`. Features, and the other three languages, come in Phase 2, each language with its first real service.

---

## Decisions already made

| Decision | Decided |
|---|---|
| Phase 1 builds a walking skeleton: the production platform end to end, with one small service. Features come in Phase 2 | 2026-12-11 |
| The first service is `whoami`, in Go: it shows the signed-in user's `namuroh_uid` and groups, and reads and writes a table of its own. It exists to prove the platform, and can be deleted later. Go because S1, S3 and S4 proved its driver, token library and generated types | 2026-12-11 |
| Everything in ADRs 0001–0010, accepted 2026-12-11 | 2026-12-11 |
| Work is tracked as GitHub issues in milestones; each PR follows the PR template, and a required check enforces its required sections | 2026-12-11 |
| Spike code is not reused (Phase 0). Phase 1's code is built fresh from the ADRs | 2026-12-07 |
| Issues this plan defers are in the `Later` milestone, so `Phase 1` holds only the skeleton's work | 2026-12-11 |

The "Assumptions to confirm" in Phase 0's plan are confirmed by the ADRs: the gateway stays in Rust (ADR 0006), Redis holds its sessions (ADR 0006), and one VM runs all services beside Autonomous Database (ADR 0001).

---

## What the skeleton is

| Piece | What it does | From |
|---|---|---|
| The VM | One A1 VM, 4 OCPUs and 24 GB, in the `namuroh` tenancy, with a reserved public IP on the database's allow list. A 50 GB boot volume and a 75 GB data volume. Built by Terraform | ADR 0001; Phase 0 open questions 2 and 5 |
| Production's database | Always Free 26ai in `namuroh`, created by Terraform, with its keep-alive and Oracle's warning emails | ADRs 0001, 0002 |
| TLS in front | A reverse proxy on the VM terminates HTTPS for namuroh.com and passes requests to the gateway | #35 |
| The gateway | Rust, rebuilt from ADR 0006's design: sign-in, sessions in Redis, one exchanged token per service | ADR 0006 |
| Keycloak | The stock image plus Oracle's drivers, as its runtime user, with the realm from a file | ADR 0004 |
| `whoami` | The one service. Checks its own tokens (ADR 0007), serves one contract (ADR 0008), holds its 2 sessions on demand (ADR 0010) | |
| The migration runner | Rebuilt from ADR 0003's design, run as a deploy step | ADR 0003 |
| Backups | The nightly job in the database, its bucket and lifecycle rule, the outside freshness check, and a scripted restore drill | ADR 0009 |
| CI and releases | Tests on every PR, on hosted arm64 runners; images built after a merge, released by digest, signed with cosign | ADR 0011 |
| Deploys | A script on the VM, run by a timer, verifies and pulls each release, runs the deploy steps, and restarts services one at a time | Phase 0 open question 4; ADRs 0003, 0004, 0010 |
| Alerts | One channel for every alert: a missing backup, a database near full, Keycloak's memory, Oracle's warnings | ADRs 0015, 0009, 0010, 0004 |

---

## Stages

Each stage ends with a check that it works, before the next starts. Issue numbers are this repo's; every item has one, in the `Phase 1` milestone.

### Stage 0 — Decisions and spikes

The unknowns that would change later stages, settled first. Each spike is the smallest test of its unknown, as in Phase 0.

- **Where CI runs (#67).** *Spike:* on this private repo, a hosted arm64 runner (or a cross-build) builds a tiny Go image, pushes it to GitHub's container registry by digest, and attests it; a container elsewhere verifies the attestation and pulls by digest. *Answered by ADR 0011:* attestations aren't available to a user-owned private repository, so releases are signed with cosign instead.
- **How production's secrets reach the VM** (#78, decision). The database passwords, Keycloak's client secrets and the dump password. Options: a root-only file the deploy writes, or OCI Vault read at start through the VM's instance principal. *Spike:* read a dummy secret from Vault in `qweezy` through an instance principal, and check what Always Free includes.
- **The domain** (#79, decision). namuroh.com's DNS is at Dynadot (its nameservers `ns1`/`ns2.dyna-ns.net`). On 2026-12-11 every name under it, made-up ones included, resolved to one address, 185.53.179.149: a wildcard record, so v1's own records are gone. To decide: keep DNS at Dynadot, with the few records set by hand or through its API, or move it to a provider Terraform manages. Then how the certificate is issued and renewed (#35); Let's Encrypt over HTTP needs no DNS access. Needed before the VM serves HTTPS. *Decided in ADR 0014:* DNS stays at Dynadot, set by hand; the domain uses no mail, so its mail records were replaced on 2026-12-11 with ones saying it takes and sends none; certificates come from Let's Encrypt alone.
- **One alert channel** (#80, decision). Every alert goes one way: for example, OCI Notifications by email, which Oracle's warnings already use (ADR 0001). *Decided in ADR 0015:* the Notifications topic `namuroh-alerts`, emailing two addresses; Oracle's events reach it through Events rules, and each job or check posts a heartbeat metric whose alarm fires on a bad value or on silence.
- **Block storage (#68).** Why v1's block volume was billed, before the VM's disks are sized. Until it's known, the VM uses its boot volume only. *Answered:* Oracle treats each volume as Always Free or paid as a whole, and a volume that doesn't fit in what's left of the free 200 GB when it's created is billed in full (Phase 0 open question 5). *Decided:*
  - **A 50 GB boot volume,** for the OS alone.
  - **A 75 GB data volume** at `/data`, for Docker's data: images, logs, and the named volumes for Redis's sessions and the proxy's certificates. A full data volume leaves the OS reachable, and the volume outlives the instance; Terraform protects it from deletion.
  - **Create a volume only if it fits** in what's left of the 200 GB, boot volume first. The two take 125 GB.
  - **A rebuild builds the new VM beside the old one,** with its own 50 GB boot volume (175 GB in all, 25 GB spare). The downtime is the switch alone: stop the old VM's services, move the data volume, start the services on the new VM, move the reserved IP. The first rebuild drill times it.
  - **Keep the overlap short.** The free A1 allowance is monthly (3,000 OCPU-hours and 18,000 GB-hours), and production at 4 OCPUs and 24 GB all month leaves room for about 6 hours of a second full-size VM in a 31-day month.
- **Staging (#66).** Whether Phase 1 needs one. The working assumption: no. `namuroh-dev` already gives pre-production database checks, and browser tests run in containers next to the app. *Decided 2026-12-12:* no standing staging in Phase 1.
  - **Why not:** production's VM uses all of `namuroh`'s free A1 compute, and namurim all of `qweezy`'s; the free AMD VMs (1 GB) can't run Keycloak; namurim has no public address; and staging on production's VM would share its memory and risk, and need a database (production's would mix in test data, and the second free slot is kept for restore drills).
  - **What does staging's job:** CI starts the whole stack in containers on every PR and runs the browser tests against it. Agents on namurim run the same stack against `namuroh-dev`, reaching it through their browser's host-port option with a test account made for it, so no production credential reaches namurim. Production deploys check health and roll back by digest, and Keycloak's schema is backed up before each upgrade (ADR 0004).
  - **The cost:** a problem on the deploy path shows up in production first, acceptable while it has no real users.
  - **Revisit when** real users arrive, a deploy-path failure gets through that CI couldn't have caught, or agents need to sign in to a deployed site.
- **The repository's layout** (#81, decision). Where services, the gateway, contracts, migrations, Terraform and the deploy files live, so CI can build only what changed.
- **One tracker (#71).** *Answered:* GitHub Issues stays namuroh's tracker. Whether Gas City's beads change that is namurim's open question, for when Gas City moves there (namurim's README, next step 5).
- **The dependency bot (#72).** *Decided in ADR 0016:* Dependabot, plus the repo's own workflow for Oracle's driver files.

*Done when:* each decision is recorded (an ADR, or this plan's decisions table) and each spike's result is written down.

### Stage 1 — The repository builds and tests itself

Everything runs locally and in CI; nothing is deployed yet.

- **CI on every PR** (#82), from Stage 0's answer: build, unit tests, and the checks below.
- **The migration runner** (#83), rebuilt from ADR 0003, with its fixes: refuse files that sort before the newest applied one (#15), one run at a time through a `DBMS_LOCK` user lock (#17), report applied files missing from disk (#19), and send each file whole as one statement, with CI's DDL check for PL/SQL blocks (#14; both decided in ADR 0003's revision). CI fails a PR that edits a migration already on `main` (#16).
- **The local stack** (#84): one Compose file with Oracle Free, Keycloak, Redis, the gateway and `whoami`, which every test starts from empty.
- **`whoami`'s contract** (#85), with generated Go types. Generator images pinned by digest (#41); try `--capitalization` while it's small (#46).
- **The Go token-check package** (#38, Go only) and **the conformance suite** (#37), run in CI against `whoami`.
- **The session-cap check** (#61): CI fails when the services' caps add up to more than 22.
- **Dependency updates** (#72, ADR 0016): `dependabot.yml`, and the repo's own workflow for Oracle's driver files. #72 closes once each has opened a PR and CI ran the matching test on it.

*Done when:* a PR that breaks a migration rule, a contract, a token check or the session budget fails CI.

### Stage 2 — The platform runs locally

- **Keycloak** (#86): its image, its realm file, and its owner run as a deploy step (ADR 0004). Decide how a realm changes after its first start (#20). Quiet its false index warnings (#21) and recycle-bin warnings (#25).
- **The gateway** (#87), rebuilt from ADR 0006: methods other than GET, with an `Origin` check (#31); decide on refresh-token revocation (#32); a restart keeps sessions (#33); rate limiting on sign-in (#36); back-channel logout (#29).
- **`whoami`** (#88): its Go pool against its profile cap (#12, Go only), and its retry on a refused connection (#62, Go only).
- **A browser test** (#34): Playwright signs in, uses `whoami`, and signs out.

*Done when:* on a fresh checkout, one command starts the stack, and the browser test passes against it.

### Stage 3 — Production's infrastructure

- **Terraform for `namuroh`** (#89): the network, the VM with its reserved IP and its boot and data volumes, production's database, the backup bucket, dynamic groups and policies, the budget (taken over from the console), and the alert topic with its subscriptions, alarms and Events rules (ADR 0015).
- **Production's keep-alive** (#90), run on the VM (ADR 0001).
- **TLS** (#35), from Stage 0's domain decision.
- **Redis** (#30): persistence, a password and memory limits.
- **VM backups** (#69): rotating volume backups within the 5 free, with at least 1 slot left. *Decided 2026-12-16:* no scheduled VM backups, and no data-volume backups for now. The VM is rebuilt from Terraform and the setup scripts with nothing lost (#163), the data volume outlives the instance, and what's on it can all be regenerated. All data lives in Oracle (ADR 0009). Data-volume backups stay a possible future feature (#180).

*Done when:* `terraform apply` from empty builds all of it, the VM serves a placeholder page over HTTPS, and namurim appears on no production allow list.

### Stage 4 — Releases and deploys

- **Releases** (#91): after a merge to `main`, CI builds each changed image, pushes it by digest, and signs it with cosign, recording `main` in the signature (ADR 0011).
- **The deployer** (#92): a script on the VM, run by a timer, holding only the public signing key and a read-only registry token. It verifies each release's signature, and that it was signed from `main`, then runs the deploy steps in order: Keycloak's schema backup and owner run when Keycloak changed (ADR 0004), migrations (ADR 0003), then each service, stopped before its new version starts (ADR 0010).
- **Rollback** (#93): redeploying the previous digests, written down and tried once. A migration isn't undone this way (ADR 0003).
- **Keycloak's upgrade test in CI** (part of #72): old version first, then the new one's owner run on top.

*Done when:* a merge to `main` that changes `whoami` reaches production with no manual step, and a rollback to the previous release works.

### Stage 5 — Data safety and alerts

- **The backup job in production** (#94): ADR 0009's job, with its check for free sessions and retry (#60). Decide its hour (#59) and how often it runs (#56); set the bucket's lifecycle rule, and test that the database can't overwrite a backup (#49).
- **The outside freshness check** (#50), **an alert before the database fills** (#64) and **Keycloak's memory** (#24), all through Stage 0's alert channel.
- **The scripted restore drill** (#51), run once against production's real backup. Decide how ADMIN's migration record comes back (#52), and test an in-place restore on Autonomous Database (#54).
- **Runbooks:** Keycloak's key rotation, tried once (#40); rotating the dump password (#57).

*Done when:* a backup that doesn't happen raises an alert, and the scripted drill restores production's latest backup with a working sign-in.

---

## Phase 1 exit criteria

- A user signs in at `https://namuroh.com`, and `whoami` shows their `namuroh_uid` and reads and writes its table.
- A merge to `main` reaches production with no manual step, and a rollback to the previous release works.
- Nightly backups run; a missing one raises an alert; the scripted drill restores production's latest backup, sign-in included.
- **The VM can be lost.** Destroying it and running Terraform and a deploy brings everything back, with no data lost, since all data lives in Oracle.
- CI checks every PR's migrations, contracts, token checks, session budget and text.
- No production credential is on namurim, and namurim is on no production allow list (ADR 0001).
- The tenancy's spending stays at $0: the budget alert never fires.
- A Phase 2 plan, drafted from what Phase 1 learned. *Done 2026-12-17:* `docs/PHASE_2_PLAN.md`.

---

## Out of scope

Left for Phase 2 or later, each with its issue open in the `Later` milestone. #12 and #62 stay in `Phase 1` for their Go part:

- **Features,** the public site, the admin UI, and any service but `whoami`.
- **Rust, TypeScript and Python services,** with what only they need: their token libraries (#39), contract servers (#44), pools and retries (#12, #62 for those languages), and the TypeScript runtime-validator question (#48).
- **Contract growth:** several schema files (#42), unions and other shapes (#43), and rolling out a breaking change across services (#45). The first service with a second contract settles these.
- **Keycloak beyond the skeleton:** measuring many users (#23), its manual migration strategy (#22), audiences through groups (#27), and a profile lookup (#28).
- **Checks that can wait:** proxy authentication for schema owners (#18), locking `db_backup` (#53), keeping old addresses after a restore (#55), a copy of backups outside `namuroh` (#58), console tools' sessions (#63), and overlapping deploys (#65).
- **Reporting go-jsonschema's null-body behavior upstream** (#47): anytime, unrelated to the skeleton.
- **Building our own sign-in provider.**

---

## Open questions

1. **Secrets:** whether OCI Vault's free allowance covers production's secrets (Stage 0's spike).
2. **The deployer:** an existing tool or a small one of our own. Few existing tools verify a signature before pulling, which is the point of it. *Decided (2026-12-14, ADR 0011):* a script of our own, run by a systemd timer, deploying from a signed release record.
