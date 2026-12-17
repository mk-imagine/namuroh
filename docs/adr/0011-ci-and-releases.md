# ADR 0011: CI and releases

**Status:** Accepted (2026-12-11). Proposed the same day. **Revised 2026-12-14** (proposed and accepted the same day): the release workflow built (#91). **Revised again 2026-12-14** (proposed and accepted the same day): how the deployer learns of a release, and where its deploy files come from (#92). **Revised once more 2026-12-14** (proposed and accepted the same day): the deployer as built (#92). **And again 2026-12-14** (proposed and accepted the same day): a rollback skips the migrations and names any it would run against (#93), and the deployer repairs the running release after a reboot (#126). **Revised 2026-12-17** (proposed and accepted the same day): Keycloak upgrades back up the schema first, and the hold is removed (#206).
**Spike:** the CI spike (#67). Results in `spikes/ci/README.md`.

## Context

Phase 0's plan left CI to Phase 1, with a working plan (open question 4): tests and image builds on GitHub's hosted runners; images released to GitHub's container registry by digest, with build attestations; and a small service on the VM that verifies and pulls each release, holding only a read-only registry token.

Two places are ruled out:
- **The production VM.** CI runs every pushed branch, the agents' unreviewed ones included, so a runner there would run that code beside production's credentials. A heavy run would also compete with production for memory.
- **namurim,** which never holds production credentials (ADR 0001).

The repository is private and owned by a personal account on the Pro plan, with no payment method on file. The VM is arm64 (ADR 0001).

## Decision

**Where CI runs.** On GitHub's hosted runners. Builds and tests use the standard arm64 runner (`ubuntu-24.04-arm`), the VM's own architecture, so images build natively with no cross-compiler or emulation.
- Actions are pinned by commit SHA. Workflows default to `contents: read`, and each job widens only what it needs.
- Every PR runs the checks Stage 1 adds (#82), beside the PR-text check.

**Releases.**
- After a merge to `main`, CI builds each changed image and pushes it to GitHub's container registry (`ghcr.io/mk-imagine/<name>`) with the workflow's own token.
- **A release is a digest.** Tags are labels for people; deploys name images only by digest.

**Signing: cosign with a key pair.** GitHub's build attestations aren't available here: "Feature not available for user-owned private repositories." Instead:
- CI signs each released image with cosign, using a private key and its password kept as secrets of a GitHub environment, `release`. **Only `main` may use that environment**, so no other branch's workflow can sign.
- **Signatures stay off Sigstore's public log.** In cosign 3, signing with a key uploads to the public log by default; an empty signing config (no Fulcio, Rekor or timestamp service) turns that off. Each signature is stored in the registry beside its image.
- **Each signature is bound to `main`** (decided 2026-12-11). CI records the commit and the branch in the signature as cosign annotations (`-a`), so a valid signature also says where the image was built.
- The public key is committed in the repository, and installed on the VM.

**The VM** holds the public key, and a classic token with only `read:packages`. Before deploying a digest, the deployer (#92) verifies its signature with the public key (`cosign verify --key … --insecure-ignore-tlog=true`), and checks that the signature's annotations name `main`. It refuses an image without a valid signature from `main`.

**As built** (revision 2026-12-14, #91; `.github/workflows/release.yaml`, `tools/release/`):
- **What a push releases:** each image whose paths changed (`tools/release/images.json`) since the last release record's commit, or every image on a manual run, or when no record verifies (revision 2026-12-14, #92). Counting from the record, not the push's own "before", matters because GitHub keeps only the newest run waiting behind a running one, and cancels the rest: a cancelled run's changes, or a failed run's, are released by the next. Images go to `ghcr.io/mk-imagine/namuroh-<name>`, tagged `sha-<commit>` and `main` for people; the digest is the release.
- **The annotations** are `commit=<sha>` and `ref=refs/heads/main`. `tools/release/verify.sh` accepts only `ref=refs/heads/main`, and a given commit when asked; the deployer uses the same script.
- **The workflow is off until the repository variable `RELEASE_ENABLED` is true.** A workflow naming an environment that doesn't exist makes GitHub create it with no branch rule, so nothing names `release` before it exists, restricted to `main`, holding the key's secrets.
- **cosign 3.1.6 runs in Docker,** pinned by digest, as whoever owns the caller's files, so the same scripts work on CI's rootful runners and under rootless Docker.

**The deployer** (revision 2026-12-14, #92):
- **A script of our own, run by a systemd timer** every few minutes (decided 2026-12-14; the plan's open question 2). Nothing runs between deploys. No existing tool found verifies a cosign signature against our key and its `main` annotation before deploying, so one would need wrapping anyway.
- **It learns of a release from a signed release record** (decided 2026-12-14). Each release run ends with one more job, after every image's job has succeeded. It publishes a small image, `namuroh-release`, holding `release.json`: the commit, and a digest for every image. That's this run's new digests, and the previous record's for every image the run didn't change. The record is tagged and signed like the images.
  - The deployer resolves `namuroh-release:main` to a digest. If it's new, it verifies the record's signature, then each listed image's, and only then deploys.
  - **Why a record:** each image is pushed by its own job, minutes apart. Polling each image's `main` tag could see whoami's new version before the migration runner's, and break the deploy order. A record makes a release whole: deployed entirely, in order, or not at all.
  - **Rollback** (#93) is redeploying the previous record, without its migrations (revision 2026-12-14). Migrations are forward-only (ADR 0003), and the older runner would refuse a schema holding migrations its files don't have. So the older release runs on the newer schema, and a rollback works only across migrations it can run on: additive ones, not a dropped or renamed column. It first lists the migrations the older release lacks (`migrate ahead`), and stops unless told to accept them (`--accept-newer-schema`), so running older code on a newer schema is always a deliberate act. Bringing the old schema back means restoring its backup, the data with it, so it's a separate runbook step for when the data itself must go back, with the backups (#94). The runbook is in `deploy/README.md`.
  - **Repair after a reboot** (revision 2026-12-14, #126): a reboot empties the in-memory folder of secrets, so Docker can't restart a service that mounts one. When nothing new is released, each run checks the running release is whole (every secret file, every service running), and if not, redeploys it, without its migrations.
  - If any image's job fails, no record is published, and production stays on the last one.
- **Production's compose file rides in the record; the deployer's code stays on the VM** (decided 2026-12-14). The VM's token reads images, but not the repository.
  - **The compose file** is built from `deploy/` into the record and signed with it, so a config change deploys like any release.
  - **The deployer itself,** the part that reads Vault and runs commands, is installed on the VM by its setup script (#126), with the public key and the timer. A change to it means running the setup script again.
  - **Before using a record's compose file, the deployer checks it against an allowlist** of ordinary container settings, and refuses the release otherwise. Refused: privileged mode, host folders, the host's network or process namespaces, added capabilities, devices and the Docker socket. Each image must be named by the record's digest. The one host folder a container gets is its own secret files (ADR 0013), mounted read-only by the deployer itself, never by the record. So the signing key chooses images and their ordinary settings, as before, and nothing more.
  - **Widening the allowlist,** for a service that needs more of the VM, is a change to the deployer, made deliberately.
- **Keycloak upgrades back up the schema first** (decided 2026-12-14; built 2026-12-17, #206). The deployer compares the record's Keycloak version (its image's `org.opencontainers.image.version` label) with the version Keycloak's schema records (`migrate keycloak-version`), not the VM's own records, so a rebuilt VM can't mistake an upgrade for a first install:
  - None yet, or the same (a rebuild): the owner run, with no backup.
  - Newer: an upgrade. After the migrations, `migrate pre-upgrade-backup` (ADR 0009), which must pass; then the owner run. A failure stops the deploy before the owner run, Keycloak running as it was; the next run tries again.
  - Older: Keycloak can't run on a newer schema. The deployer keeps Keycloak and `keycloak-config` at their running digests and deploys the rest; with no Keycloak running, it refuses.
  - A repair never upgrades: it restores what ran, and a deploy of the record upgrades.
  - The running Keycloak is read before a deploy rewrites its record's files. Before this, a repair or redeploy of a held release started the record's newer Keycloak on the older schema, which stopped it.

**The deployer, as built** (revision 2026-12-14, #92; `deploy/deployer/`):
- **It renders each record's compose file in a sandbox:** a container with no network that sees only the record. So `env_file`, `include` and `extends` can't read the VM's files, and interpolation sees only the images, `SECRETS_DIR` and production's settings file. The allowlist checks that rendered file, and every later step deploys from it, never from the record's own.
- **The images it checks against are the ones it deploys:** the record's, or with Keycloak kept as it runs. The running image is verified again before it's kept.
- **Keycloak's two versions:** the schema's comes from `migrate keycloak-version`, which reads Keycloak's own `MIGRATION_MODEL` table; the image's, from its `org.opencontainers.image.version` label.
- **The metadata check is a bare TCP connect** from a container on each of the project's networks. The endpoint answers a request without Oracle's header with 401, which an HTTP check would mistake for out of reach.
- **After a rollback,** the timer holds while `main` is still the release rolled back from, and deploys the next newer one.
- **Its own images** (Docker's CLI with Compose, busybox, Oracle's CLI) are pinned by digest in the script. Dependabot doesn't read those pins, so they're updated by hand.

## Evidence

The CI spike, 2026-12-11, on this repository:

| Check | Result |
|---|---|
| The arm64 runner | Runs for this private repository: aarch64, 2 CPUs, 7.9 GB. A small Go image built and pushed in 25 s; the whole job took 46 s |
| A cross-build on an amd64 runner | Also works for Go, with no emulation: 33 s to build and push, 67 s for the job |
| Pushing by digest with the workflow's token | Works |
| GitHub's build attestations | Refused: "Feature not available for user-owned private repositories. To enable this feature, please make this repository public." Nothing reached the public log |
| Signing with the environment's key | Works; nothing reached the public log (Rekor holds no entry for the digest) |
| The same workflow from another branch | Refused before any step ran: "Branch "spike/ci-other" is not allowed to deploy to spike-release due to environment protection rules." |
| From outside GitHub, with a `read:packages` token | Pulled and ran the image by digest; cosign verified its signature; it refused an unsigned image ("no signatures found") |
| The same token, pushing or reading code | Refused both: "The token provided does not match expected scopes", and HTTP 404 |

**The release scripts** (revision 2026-12-14), against a throwaway registry and throwaway keys, with cosign on a Docker network with no internet, so signing couldn't reach the public log: a release signed for `main` and a commit verifies; another commit, another key, an unsigned image and a signature recording another branch are each refused for that reason, as are a tag in place of a digest and a wrong password.

**The deployer** (revision 2026-12-14, #92): `deploy/deployer/test.sh` runs the real deployer against real signed records in a throwaway registry, with stand-in images that log each step. 34 checks pass:
- a first deploy runs in order, with the secret as a file; the next run finds nothing to do;
- a changed service restarts alone;
- a rollback holds while `main` is still the release rolled back from;
- a Keycloak upgrade backs up its schema, then runs the owner run; a failed or timed-out backup stops it, Keycloak running as it was; a Keycloak older than its schema is kept; a same-version rebuild deploys with no backup (#206: 115 checks);
- a record signed with another key, privileged mode, and a reachable metadata endpoint are each refused, with nothing changed.

`migrate keycloak-version` reads `none`, then the image's own version, around a real owner run (`services/keycloak/test.sh`).

**The release record** (revision 2026-12-14, #92), against the same throwaway registry: the first record needs every image; a later one keeps the previous digest of each image it didn't release; an unsigned image, one signed for another commit, or a missing one publishes nothing and leaves `main` on the last record; a record that doesn't verify counts as none.

## Consequences

- **Runner time comes from one monthly allowance for the whole account:** Pro includes $18 of compute a month for private repositories, about 3,600 minutes on arm64 at $0.005 a minute (GitHub's billing docs, read 2026-12-11). With no payment method, CI stops when it's used up, until the next month. namuroh's use is small (14 minutes in December, read on 2026-12-11), but other repositories share the allowance: `dev-infra` used 1,073 minutes in the same days.
- **The registry costs nothing today.** GitHub says container storage and bandwidth are currently free, and promises at least a month's notice before that changes (read again 2026-12-14: "Container image storage and bandwidth for the Container registry is currently free").
- **Two secrets stand between an attacker and production's images.** Pushing a malicious release takes both the signing key and a token that can write packages; either alone is not enough.
- **The signing key is long-lived.** It needs a rotation procedure, and a plan for its loss: a new pair, with the new public key on the VM.
- **The VM's token reads more than namuroh.** A classic `read:packages` token reads every container package of the account. Today the only private one is namuroh's. It can't push, or read code. If other private images appear, the alternative is Oracle's registry in the `namuroh` tenancy: the VM pulls through its instance principal with no stored token, and CI holds a push-only credential for that tenancy.
- **Any workflow on `main` can use the `release` environment,** so changes to workflows go through PRs, under `main`'s ruleset.
- **What the signing key can do stays where it was** (revision 2026-12-14): choose which images run, with ordinary container settings. Production's data was already within its reach, since the migration runner's image is given the database's admin password at each deploy. It can't reach the VM itself, because the deployer refuses a compose file that would hand a container the VM.
- **A change to the deployer's code needs the setup script run again,** over WireGuard. That's rare and deliberate: as for #206's Keycloak backup step, or when the allowlist widens.
- **Public-log checks are off by design.** Verification skips the transparency log (`--insecure-ignore-tlog=true`), and cosign warns about it each time. The public key is the trust.

## Alternatives considered

- **GitHub's build attestations,** the plan's choice. Not available to a user-owned private repository.
- **cosign's keyless signing.** No key to manage, but every signature goes into Sigstore's public log, naming the repository and the workflow.
- **Digests from a reviewed source, unsigned.** The VM would deploy only digests listed on `main`. No key to manage, but recording each release on `main` adds a manual merge per release, or extra machinery.
- **Making the repository public,** where attestations work for free. Everything in it would become public.
- **Moving the repository into an organization.** Untested whether an organization's private repositories get attestations without Enterprise Cloud.
- **The deploy steps in the record too** (revision 2026-12-14). Nothing to update by hand, but the steps would run outside the containers with the deployer's reach, which is every secret (ADR 0013), so the signing key could run anything on the VM. An unchecked compose file is no safer: it can hand a container the whole VM.
- **The compose file fixed on the VM too** (revision 2026-12-14). The key would choose only images, but every config change would need a manual copy, and the deployer would have to hold any release whose config didn't match the VM's copy.
- **Polling each image's `main` tag** for the deployer (revision 2026-12-14). No record job, but it could deploy half a release out of order, and rollback would need its own record of what was deployed.
- **Public images** (reconsidered 2026-12-14). The VM would hold no registry token, but the images' code and exact versions would be readable by anyone, and a secret ever baked into one would leak the moment it's pushed. Signatures, not privacy, keep production's images genuine either way. Private images stay: the token's wider reach matters little while namuroh's are the account's only private packages.
- **Oracle's registry** (reconsidered 2026-12-14). The service is free, but stored images are billed at Object Storage's rate, and it isn't on Always Free's list. Its documentation describes only an IAM user's auth token for pulls and pushes, so the VM would likely still hold a token, and CI would need a long-lived one too.
- **Cross-building on amd64 runners.** Works for Go, at a slightly higher per-minute rate. The fallback if arm64 runners become unavailable; Rust would then need a cross toolchain.

## Open for Phase 1

- **Which digest the deployer deploys,** and how it learns of a new release (#92). *Decided (revision 2026-12-14):* a signed release record; see The deployer.
- **Runbooks:** rotating the signing key, and the VM's token; and what to do if either leaks.
- **The token's expiry,** and a reminder before it lapses.
- **Build caching,** and the Rust gateway's build time on arm64 runners.
- **The shared allowance:** whether to watch the account's monthly usage, so other repositories can't use up namuroh's CI late in a month.
