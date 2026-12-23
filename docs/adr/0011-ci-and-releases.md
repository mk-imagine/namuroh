# ADR 0011: CI and releases

**Status:** Accepted (2026-12-11). Proposed the same day. **Revised 2026-12-14** (proposed and accepted the same day): the release workflow built (#91). **Revised again 2026-12-14** (proposed and accepted the same day): how the deployer learns of a release, and where its deploy files come from (#92). **Revised once more 2026-12-14** (proposed and accepted the same day): the deployer as built (#92). **And again 2026-12-14** (proposed and accepted the same day): a rollback skips the migrations and names any it would run against (#93), and the deployer repairs the running release after a reboot (#126). **Revised 2026-12-17** (proposed and accepted the same day): Keycloak upgrades back up the schema first, and the hold is removed (#206). **Revised 2026-12-19** (proposed and accepted the same day): the deployer's own files come from the signed release record, and the deployer installs them (#233). **Revised 2026-12-20** (proposed and accepted the same day): a rollback installs the older record's files only at its end, once that record runs, so a rollback that stops leaves them as they were (#260). **Revised 2026-12-23** (proposed 2026-12-22, accepted 2026-12-23): every service is locked down by default, with a read-only root filesystem, no capabilities and no new privileges, and CI fails one that isn't unless an exception names it with the reason; the allowlist accepts one security option, `no-new-privileges:true` (#251).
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
- **Production's compose file and the deployer's own files ride in the record** (decided 2026-12-14 for the compose file; for the deployer's files, revision 2026-12-19, #233). The VM's token reads images, but not the repository.
  - **The compose file** is built from `deploy/` into the record and signed with it, so a config change deploys like any release.
  - **Before using a record's compose file, the deployer checks it against an allowlist** of ordinary container settings, and refuses the release otherwise. Refused: privileged mode, host folders, the host's network or process namespaces, added capabilities, devices and the Docker socket. Each image must be named by the record's digest. The one host folder a container gets is its own secret files (ADR 0013), mounted read-only by the deployer itself, never by the record. So through the compose file, the signing key chooses images and their ordinary settings, as before, and nothing more; the deployer's own files are below.
  - **Widening the allowlist,** for a service that needs more of the VM, is a change to the deployer, made deliberately.
  - **The allowlist accepts one security option, `no-new-privileges:true`** (revision 2026-12-23, #251). It only takes privileges away: a program the container runs gains none from a setuid bit or a file capability. Every other value stays refused, among them `seccomp=unconfined`, `apparmor=unconfined`, `label=disable` and `no-new-privileges:false`, which would lift the VM's own confinement of a container. This widens what the signing key may set by one value that can only narrow a container.
- **Every service is locked down by default** (revision 2026-12-23, #251), in production's compose file and in the local stack's:
  - **A read-only root filesystem** (`read_only: true`). Code that gets into a container can't change its programs or leave tools on its disk. What a service writes goes to a named volume it already has (Redis's `/data`, the front door's `/data`, the renderer's `/published`), or to a tmpfs, emptied at each start, that the service lists in its own `tmpfs`. A tmpfs is for scratch only: anything that must outlive a restart needs a volume.
  - **No Linux capabilities** (`cap_drop: [ALL]`), and **no new privileges** (`security_opt: ["no-new-privileges:true"]`).
  - **Through one block,** each file's `x-locked`, merged into each service (`<<: *locked`). A new service starts from it.
  - **CI checks both files** (`deploy/deployer/hardening.py`, run by `check-release.sh` in the `deployer` job): each service sets all three, unless its file's short exception list excuses it, with the reason. An exception for a service the file doesn't have, or for a setting the service sets after all, fails too, so the list stays true. Today the one exception is the local database, Oracle Free, which writes throughout its own folders; production runs no database container.
  - **A service in both files sets the same** for these and its tmpfs, so the browser test and the conformance suite, which run the local stack, run production's settings.
  - **Not a check at deploy time.** `plan.py` limits what the signing key may hand a container; a read-only root guards against code that gets into a container. The compose file reaches production only through `main`, where CI ran the check.
  - **The deployer's own files** go in the record's `deployer/` folder, signed with it: those `deploy/deployer/files.txt` lists, which are `deployer.sh`, `plan.py`, `self-install.sh`, the drill, the backups' check, the keep-alive, their units, and the release tools the deployer verifies with. `files.sha256` lists each file's mode and SHA-256, and `release.json` names their version: `files.sha256`'s own SHA-256. A change to any of them publishes a record. **Why:** on 2026-12-18 the restore drill failed because the VM's drill predated the pages service. A deploy had brought the migrations, but not the drill that restores them. Now the deploy that brings a migration also brings the drill that understands it.
  - **The deployer installs them after it verifies the record, before the deploy steps;** a rollback, at its end (below, revision 2026-12-20). It is the running version that installs, never the new one:
    - It checks the record's files: exactly what `files.sha256` lists, each matching, each a path in `deploy/deployer/` or `tools/release/`, with no key and none of the files below that a release never installs.
    - It stages them whole, and checks that each script and each Python file parses. The new `deployer.sh self-test` must then pass.
    - It points `/opt/namuroh` at the new version, in `/opt/namuroh-deployer/versions/<version>`, by one rename. The version before stays.
    - It writes the release's units that changed, runs `daemon-reload`, and enables and starts a timer that is new. A unit the release dropped is logged, for removal by hand.
  - **The new files take effect on the next run** (decided 2026-12-19). The run that installs goes on with its own files: each script finds its folder by its real path, not the link. **Why not switch mid-run:** the rename itself is atomic, but a run that switched halfway would use its old `deployer.sh` with the new `plan.py` and release tools. That mix was never tested. The cost is one run, five minutes: a record that needs the new deployer's code to deploy fails once, and the next run, the new version's, deploys it.
  - **A new version is on trial until a run of it verifies a record or ends well.** The deployer's unit runs `launch.sh`, which counts the new version's failures. After 3 in a row, it points `/opt/namuroh` back at the version before, under the deploy lock, and lists the failed version in `self/bad`, which the deployer won't install again. So a broken `deployer.sh` can't stop every later deploy:
    - one that doesn't parse, or fails its self-test, is never installed;
    - one that passes both and then fails is rolled back within about 15 minutes, its units with it.
    - A run that finds the lock taken counts for nothing, nor does the run that installed the new version: that run was the older version's.
  - **Installs are whole.** Staging happens beside the versions, then one rename switches the link. A refusal at any step leaves the link, the units and the running files as they were. A refusal doesn't stop the deploy, and the alarm below reports it.
  - **A rollback installs the older record's files too,** as it brings back the rest of that record, **but only at its end, once that record runs** (revision 2026-12-20, #260). A rollback that stops, refused at its schema check (#164) or failed after it, leaves them as they were. A repair after a reboot installs nothing: it restores what runs.
    - **Why at its end:** the timer tries `main`'s record again, never a rollback. An ordinary deploy that fails after installing is tried again at the next run, and its record and its files meet when it succeeds. A rollback that stops leaves the newer record running, and every later run finds that record up to date. Before, the rollback installed the older files first, so a refused rollback left them under the newer release, with its timers' scripts and units, until the next release or `send-deployer.sh`. `deployer_files_ok` read 0 all that time (found with #164).
    - **Why ordinary deploys still install first:** a deploy that fails later still brings the record's files, and the next run is theirs. So a record that only the new files can deploy, such as one a widened allowlist lets through, fails once and deploys at the next run. If the install came after the checks, such a record would wait for `send-deployer.sh`: the files that would let it through would never be installed.
    - **The trial is unchanged.** The older version goes on trial like any other. The rollback's run was the newer version's, so it counts for nothing, and the next run, the older version's, ends the trial or counts toward a fallback. After `--accept-newer-schema`, the installed files are the running record's, and `deployer_files_ok` is 1.
  - **`deployer_files_ok`,** posted with every heartbeat: 1 when the installed version is the one the running record carries, else 0, and the log says which versions differ. The alarm "the deployer's files aren't the running release's" fires after an hour of 0s.
- **What a release never installs:** only `infra/client/send-deployer.sh`, run by hand, installs these:
  - **the release key's public half,** the trust root. A release must never be able to change the key that verifies releases, so a new key is always a manual step. The key lives outside the installed files (`/etc/namuroh/cosign.pub`); the list refuses any key, and the deployer refuses to install if its `PUBLIC_KEY` is inside them;
  - **`launch.sh`, and the deployer's own unit and timer:** what runs the deployer, and falls back. A broken release can't break its own fallback;
  - **the settings** (`deployer.env`, `settings.env`), **`install-deployer.sh`**, and the VM's setup scripts;
  - **the registry token** stays a Vault secret set by hand (ADR 0013).
- **`send-deployer.sh` stays** for the first install, a rebuilt VM, a new key, a change to what a release never installs, and emergencies. It installs the same version a record of that commit would.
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

**Locked down, as built** (revision 2026-12-23, #251). What each service writes, found by `docker diff` on every container of the local stack, run from empty and used through the front door (the app, a published page, quake watch's list, a sign-in's start, Keycloak's discovery document):

| Service | Writes outside its volumes | Its tmpfs |
|---|---|---|
| whoami, the pages service, quake watch, the renderer, the gateway, the migrations | nothing | none |
| Keycloak, its owner run | the JVM's and Vert.x's files and uploads in `/tmp`; the transaction log's folders in `/opt/keycloak/data`, which hold no file in use; the owner run's `kcadm.sh` sign-in, in `/tmp` | `/tmp`, `/opt/keycloak/data` |
| keycloak-config | the JVM's files in `/tmp` | `/tmp` |
| Redis | `start.sh`'s ACL file, which holds the password, in `/tmp` | `/tmp` |
| The app's server (Caddy) | its instance ID and storage locks in `/data` | `/data` |
| The front door (Caddy) | its autosaved config in `/config`. Locally, Caddy's own CA also went into the container's trust store; now Caddy logs that it can't install it, and serves. Nothing used it there: the gateway trusts that CA from `proxy-ca`'s copy | `/config` |

Two images changed, so that each runs with no capability:
- **Redis runs as `redis` from the start** (`USER redis`). Started as root, the stock entrypoint fixes `/data`'s owner and drops to `redis` with no capabilities itself, but only when it holds the capabilities to switch users. With none, it would run Redis as a root that can't open the volume's files, which are `redis`'s. The image's `/data` is `redis`'s, so a new volume is too, and an existing one, written by the old image, opens as before.
- **The front door's Caddy carries no file capability.** The builder image sets `cap_net_bind_service` on the binary it builds (`XCADDY_SETCAP=1`), and the kernel won't start a binary whose file capabilities exceed the container's: `exec /usr/bin/caddy: operation not permitted`. The proxy runs as root, and Docker lets a container bind ports below 1024 with no capability (`net.ipv4.ip_unprivileged_port_start=0`), so its build sets `XCADDY_SETCAP=0`. The app's server, Caddy's stock image, needs no change.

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

**The deployer's own files** (revision 2026-12-19, #233): `deploy/deployer/test.sh` runs the real deployer through `launch.sh`, from a link to an installed version, as on the VM, against real signed records in a throwaway registry. 196 checks pass, 81 of them new for #233:
- a record with new files installs them by one rename, keeps the version before, writes a new unit and enables its new timer; the next run is the new version's, and ends its trial;
- a record signed with another key installs nothing;
- a signed record with an altered file, a key, a path out of the deployer's folders, or a `release.json` naming other files, deploys but installs nothing, with the release key unchanged;
- a new `deployer.sh` that doesn't parse, or fails its self-test, is never installed, with nothing left half-staged;
- one that passes both and then fails three runs is rolled back by `launch.sh`, its units with it, and isn't installed again; a fixed release then installs.

**A rollback and the deployer's own files** (revision 2026-12-20, #260): `deploy/deployer/test.sh` runs the rollbacks at the link, as the runbook does. 257 checks pass, 51 of them new:
- a rollback refused at its schema check leaves the installed version, its units, the version kept for a fallback and the trial as they were, and posts no heartbeat; the next run is up to date, with `deployer_files_ok` 1;
- a rollback with `--accept-newer-schema` that fails after the check (the realm's step, failed on purpose) leaves them too, posting `deploy_ok` 0 and `deployer_files_ok` 1;
- one that goes through installs the older record's files and units, with `deployer_files_ok` 1, and the next run, the older version's, holds after the rollback and ends its trial;
- an ordinary deploy still installs first: a record whose compose file only its own `plan.py` allows fails once at the allowlist, installing its files, and the next run, the new version's, deploys it.

Mutations, each caught by `deploy/deployer/test.sh`:
- the install at verification for every run, as before: 10 checks fail, among them the issue's reproduction (the next run is up to date, and posts `deployer_files_ok` 0);
- a rollback's install right after its schema check: 5;
- a rollback that never installs: 6;
- every run's install after the checks: 11;
- every run's install at its end: 6.

`tools/release/test.sh` (41 checks, 13 new): every record carries the deployer's files exactly as `files.txt` lists them, and its version in `release.json`. A list naming a key, the deployer's own unit, `launch.sh`, or a path outside the deployer's folders, or one leaving out `deployer.sh`, publishes nothing. `deployer-files.sh check` refuses an altered file, an unlisted one and a missing one.

**Mutations,** each caught:
- `record.sh` not putting the deployer's folder in the record: `tools/release/test.sh`, 4 checks fail;
- `deployer-files.sh check` accepting an altered file: `tools/release/test.sh`, 1 check fails;
- the deployer installing the record's files before verifying it: `deploy/deployer/test.sh`, 14 checks fail;
- `launch.sh` never falling back after a broken new `deployer.sh`: `deploy/deployer/test.sh`, 17 checks fail;
- `deployer-files.sh` allowing a key, so a release could change the trust root: `deploy/deployer/test.sh`, 9 checks fail. (`tools/release/test.sh` still passes, because its lists that name a key are refused by the path rule first.)

**Locked down** (revision 2026-12-23, #251), on the local stack, under rootless Docker 29.10, with every service but the database locked down:
- **What each service writes:** `docker diff` on every container, unhardened, after a run from empty used through the front door: the table above.
- **The suites, each passing,** on 2026-12-22: the browser test (`tools/browser/test.sh`, 35 tests: sign-in through Keycloak, the app, a published page, quake watch, the gateway's token refreshes, and a restart over an emptied volume); the conformance suite against whoami (85 passed, 10 skipped), the pages service (221 passed, 4 skipped) and quake watch (58 passed, 36 skipped); Keycloak's test (`services/keycloak/test.sh`, 49 checks, its owner run and `migrate keycloak-version` among them); the migrations' apply check (`tools/migrate/apply-check.sh`, 56 checks, the pre-upgrade backup's among them); and the deployer's test (`deploy/deployer/test.sh`, 257 checks), which deploys its own records, not this file.
- **Again on 2026-12-23,** on `main` with its new base images, the restore drill's changes (#267) and the browser test's image on plain Python (#278): the browser test (35 tests) and the deployer's test (257 checks) pass, and so does `check-release.sh`, which still fails production's gateway without `read_only`.
- **Each image change:** Caddy built with `XCADDY_SETCAP=1` doesn't start under `cap_drop: [ALL]` (`exec /usr/bin/caddy: operation not permitted`); built with `0`, it serves on 80 and 443, read-only, with no capability. A Redis volume written by the old image (a key, then a restart) opens in the new one, read-only with no capability, and the key reads back.
- **The check:** `check-release.sh` passes. `hardening.py`'s tests (8) cover a missing or false setting in either file, a tmpfs that differs between the two, a new service with none of the three, an exception confined to its own file, and a stale one. `plan.py`'s tests accept `no-new-privileges:true` and refuse `seccomp=unconfined`, `apparmor=unconfined`, `label=disable`, `label:disable`, `systempaths=unconfined`, `no-new-privileges:false` and `no-new-privileges=false`.

**Mutations,** each caught by `check-release.sh`, which exits 1: production's gateway without `read_only` (the issue's test); production's quake watch with `read_only: false`; the local Redis without its tmpfs; a new production service with none of the three.

Not tried here: production's rootful Docker, where Caddy binds 80 and 443 with no capability through the same sysctl, Docker's default there too; a Let's Encrypt renewal, which writes to the front door's volume; and the first deploy failing once at the older allowlist, as `deploy/deployer/test.sh` shows for any widened allowlist.

## Consequences

- **Runner time comes from one monthly allowance for the whole account:** Pro includes $18 of compute a month for private repositories, about 3,600 minutes on arm64 at $0.005 a minute (GitHub's billing docs, read 2026-12-11). With no payment method, CI stops when it's used up, until the next month. namuroh's use is small (14 minutes in December, read on 2026-12-11), but other repositories share the allowance: `dev-infra` used 1,073 minutes in the same days.
- **The registry costs nothing today.** GitHub says container storage and bandwidth are currently free, and promises at least a month's notice before that changes (read again 2026-12-14: "Container image storage and bandwidth for the Container registry is currently free").
- **Two secrets stand between an attacker and production's images.** Pushing a malicious release takes both the signing key and a token that can write packages; either alone is not enough.
- **The signing key is long-lived.** It needs a rotation procedure, and a plan for its loss: a new pair, with the new public key on the VM.
- **The VM's token reads more than namuroh.** A classic `read:packages` token reads every container package of the account. Today the only private one is namuroh's. It can't push, or read code. If other private images appear, the alternative is Oracle's registry in the `namuroh` tenancy: the VM pulls through its instance principal with no stored token, and CI holds a push-only credential for that tenancy.
- **Any workflow on `main` can use the `release` environment,** so changes to workflows go through PRs, under `main`'s ruleset.
- **What the signing key can do** (revision 2026-12-14, widened 2026-12-19): choose which images run, with ordinary container settings, and, since #233, the deployer's own files. Production's data was already within its reach. The allowlist still refuses a compose file that would hand a container the VM. The VM itself is now within the key's reach through the deployer's files, which run as root.
- **The signing key now reaches the VM itself** (revision 2026-12-19). It already chose images and their ordinary settings, and the migration runner already got the database's admin password at each deploy. Now it also chooses the scripts the deployer runs as root, and the deployer reads every secret the VM may read (ADR 0013). Before, a change to the deployer reached the VM only when someone ran `send-deployer.sh`. Now it reaches the VM like any release, after review on `main`, through the `release` environment. A leaked signing key would now mean root on the VM, not only control of its containers. Rotation and the response to a leak (Open, below) matter more.
- **A change to the deployer's code deploys like any release.** `send-deployer.sh` is needed once after #233, to bring the new layout and `launch.sh`, then only for what a release never installs.
- **A broken deployer is rolled back, not repaired.** The fallback restores the version before. A fix comes in a newer release, or by `send-deployer.sh`.
- **A rollback runs on the newer deployer to its end** (revision 2026-12-20). Before, a rollback that failed partway had already installed the older record's deployer, so a second try ran that one. Now a second try runs the same, newer deployer, which must be able to deploy the older record. Where it can't, `send-deployer.sh` from the older release's commit installs the older deployer by hand.
- **A fallback can be wrong.** Three failures before the new version verifies a record also happen when Vault or the registry is down for 15 minutes right after an install. The deployer then keeps the older version until a newer release, or until the version's line is removed from `self/bad`, and the alarm says so. That's a stale deployer, not a stopped one.
- **A service that writes somewhere new fails at once** (revision 2026-12-23): "Read-only file system" in its log, in the local stack's tests before production. The fix is a tmpfs for scratch, or a volume for what must last, never an exception for a folder.
- **A tmpfs is memory.** Its files count against the container's memory, and Keycloak's against its limit (ADR 0004); the others have no limit. Each holds only small scratch files today; none has a size cap.
- **The first deploy of this revision fails once** (revision 2026-12-23): the running deployer's `plan.py` refuses `security_opt`, after installing the record's files, and the next run, the new version's, deploys it, as for any widened allowlist (above). One `deploy_ok` 0 is posted; the alarm needs 15 minutes of failures.
- **The front door still runs as root,** now with no capability. Moving it to a user of its own would need the certificates' volume re-owned; not done here.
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
- **Keep the deployer's code on the VM, and alarm when it falls behind** (revision 2026-12-19, #233). The deployer would compare its files with the running record's commit, and an alarm would fire when they differ. The signing key's reach stays where it was, but nothing installs the files: a person still must run `send-deployer.sh`, and the drill stays wrong until then. Kept as a check (`deployer_files_ok`), not as the fix.
- **A line in the PR template** for changes under `deploy/deployer/`: "send-deployer after merge" (revision 2026-12-19). A stopgap: #219's and #225's checklists already missed it.
- **Switch to the new files mid-run** (revision 2026-12-19), by re-running the new deployer once they're installed. The deploy would use the new code at once, but the new version's first run would be a deploy rather than a cheap check. A half-old, half-new run is the other way to switch mid-run, and wasn't tested at all.
- **The fallback in the deployer itself** (revision 2026-12-19). A `deployer.sh` that doesn't run can't fall back, so the fallback lives in `launch.sh`, which only `send-deployer.sh` installs.
- **The deployer's own unit from the release** (revision 2026-12-19). A broken `ExecStart` would stop the deployer before `launch.sh` could run, so the unit stays manual.
- **A rollback's install right after its schema check** (revision 2026-12-20, #260), not at its end. A refused rollback would leave the files alone, but one that passed the check and then failed partway would leave the same drift: the older files under the newer record, which no timer run deploys again.
- **Every run's install after the checks, or at its end** (revision 2026-12-20). The simplest order, but a record that needs its own deployer files to pass a check, such as a widened allowlist, would never deploy: the old files refuse it before the new ones are installed. It would also lose a deploy that fails later bringing the record's files.
- **Checking at deploy time** (revision 2026-12-23): `plan.py` refusing a service that isn't locked down. The key already chooses every image, and a read-only root guards against what runs inside a container, not against the key; and a slip would stop a deploy instead of failing a PR. CI's check on `main` is enough, as for the rest of the compose file's content.
- **Checking production's file alone** (revision 2026-12-23). Simpler, but the local stack could drift, and its tests would no longer run production's settings.
- **Keeping one capability for the front door** (revision 2026-12-23): `cap_add: [NET_BIND_SERVICE]`, which the allowlist refuses by design, or a `cap_drop` list of every default capability but that one. Either keeps a capability Caddy doesn't need, to run a binary marked for it; removing the mark is the fix.
- **An exception for Redis** (revision 2026-12-23): its capabilities kept, as its entrypoint drops them for Redis itself. Simpler, but its start would run as root with the default capabilities, and `USER redis` costs nothing.
- **Staging the files at verification, and switching at the end** (revision 2026-12-20). For an ordinary deploy, the switch must still come before the deploy steps, for the reason above, so only a rollback would wait for its end, as chosen. Staging would add a copy to keep between the two and to remove after a stop, and `self-install.sh` would split into two steps, for nothing the chosen order lacks.

## Open for Phase 1

- **Which digest the deployer deploys,** and how it learns of a new release (#92). *Decided (revision 2026-12-14):* a signed release record; see The deployer.
- **Runbooks:** rotating the signing key, and the VM's token; and what to do if either leaks. *More pressing since #233:* the signing key now reaches the VM through the deployer's files.
- **The token's expiry,** and a reminder before it lapses.
- **Build caching,** and the Rust gateway's build time on arm64 runners.
- **The front door as a user of its own** (revision 2026-12-23), and a size cap for each tmpfs.
- **The shared allowance:** whether to watch the account's monthly usage, so other repositories can't use up namuroh's CI late in a month.
