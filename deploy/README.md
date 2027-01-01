# deploy

What production runs from: the deployer, production's compose file, and the public key that verifies each release's signature (ADR 0011). Layout: ADR 0012.

| Path | What |
|---|---|
| `cosign.pub` | The release key's public half. The VM gets the same file |
| `deployer/deployer.sh` | The deployer: deploys the newest signed release record, whole and in order |
| `deployer/plan.py` | Its reading of a record: the images it lists, and the allowlist for its compose file |
| `deployer/namuroh-deployer.service`, `.timer` | systemd: a run every five minutes, and one after boot, through `launch.sh`. Installed by hand only (`send-deployer.sh`) |
| `deployer/files.txt` | The deployer's own files each release record carries, and the deployer installs from it (#233): below, [The deployer's own files](#the-deployers-own-files) |
| `deployer/self-install.sh` | How the deployer installs them: checked, staged, self-tested, then switched by one rename |
| `deployer/launch.sh` | What the unit runs: the deployer, and the fallback to the version before when a new one keeps failing. Installed by hand only |
| `deployer/test.sh` | The deployer against real signed records in a throwaway registry |
| `deployer/backup-age.sh`, `namuroh-backup-check.service`, `.timer` | The backups' outside check (ADR 0009, #50): hourly, the newest dump's age, posted as `backup_age_hours` for the alarm "no recent backup". It also posts the restore drill's and the keep-alive's ages, the last drill's result, Keycloak's index check, Keycloak's memory, quake watch's data's age, the lottery's jackpots' age and whether their job has stopped, and the certificates' lifetime left (below). Its test: `backup-age-test.sh` |
| `deployer/drill.sh`, `drill.py`, `namuroh-drill.service`, `.timer` | The restore drill (ADR 0009, #51): monthly, a fresh Always Free database in `namuroh-drill`, the newest nightly backup restored and checked, then deleted. Its offline tests: `test_drill.py`, and `drill-test.sh` for the cleanup and the dump password's version, with stand-ins; the rest, below |
| `deployer/keepalive.sh`, `keepalive.py`, `namuroh-keepalive.service`, `.timer` | The database's keep-alive (ADR 0001, #90): daily, signs in as `keepalive` and runs one query, so Always Free never stops the database. Its tests: `test_keepalive.py`, and `keepalive-test.sh` with stand-ins |
| `deployer/check-release.sh` | Production's compose file passes the allowlist, and every secret it names is one Vault's policy allows. Then `hardening.py`, below |
| `deployer/hardening.py` | Each service, in production's compose file and the local stack's, is locked down (#251), and in production's each takes only its own runtime secret: below, [Production's compose file](#productions-compose-file). CI runs it; not one of the deployer's own files |
| `release/compose.yaml` | Production's compose file, carried in each release record (#92) |

## The deployer

A script of our own, run by a systemd timer, as root (ADR 0011, ADR 0013). Nothing runs between deploys. Each run reads `namuroh-release:main`; if that record isn't running yet, it deploys it:

1. **Verifies** the record's signature, then every image it lists: signed by `cosign.pub`, from `main`. Then **installs the deployer's own files** the record carries, for the next run (#233, [below](#the-deployers-own-files)). A rollback installs them only at its end, once it has gone through (#260).
2. **Renders** the record's compose file in a sandbox: a container with no network that sees only the record, so `env_file`, `include` and `extends` read nothing from the VM, and interpolation sees only the images, `SECRETS_DIR` and the settings file. Every later step uses that rendered file, never the record's own.
3. **Checks it against the allowlist** (`plan.py check`): ordinary container settings only. Refused, among others: privileged mode, added capabilities, devices, host folders, the host's network or process namespaces, any security option but `no-new-privileges:true` (#251), an image the record doesn't list, a secret outside `SECRETS_DIR` or named `deployer-…`, and any setting not on its lists.
4. **Writes each secret a service names,** read from Vault, to `SECRETS_DIR`: a root-only folder (0700) in memory, each file readable (0444) so a container's own user can read what's mounted into it, at `/run/secrets/<name>` (ADR 0013). A service may also name `<name>.version`: the same read's version number (#169), so the two always agree.
5. **Refuses to go on if any container can reach the metadata endpoint,** a bare TCP connect from a container on each of the project's networks (ADR 0013's firewall rule). A probe that can't run refuses too: it proves nothing either way. **Then the same for port 443** (ADR 0021, "Egress"), once [the egress rules](#the-egress-rules) are on the VM: the networks `front` and `exit` must reach the registry, and no other of the project's may. Until they're there it says that it didn't check, and goes on.
6. **Compares Keycloak's version with its schema's** (`migrate keycloak-version`), when Keycloak's image changed. None yet, or the same (a rebuild): the owner run, with no backup. Newer: an upgrade, backed up first (step 7, [Upgrading Keycloak](#upgrading-keycloak)). Older: Keycloak can't run on a newer schema, so Keycloak and `keycloak-config` stay as they run, and the rest deploys.
7. **Deploys in order:** the migrations; for an upgrade, the backup of Keycloak's schema (`migrate pre-upgrade-backup`), which must pass; Keycloak's owner run and Keycloak, when Keycloak changed; its realm (`keycloak-config`); any other `deploy` step; then each other service, in dependency order, one at a time, each stopped before its new version starts (ADR 0010); then removes services the record dropped.

A failure stops the run where it is, and the next run tries again. **Every run ends with a heartbeat** (ADR 0015): the metric `deploy_ok` in the namespace `namuroh`, 1 when the run ended well (deployed, repaired or up to date), 0 when it failed. Two kinds of run deploy nothing on purpose, and post nothing (#164): a run that finds another deploy holding the lock skips (the timer's unit still ends well), and a refusal by design, as a rollback's at its schema check, exits 1 but isn't a failed deploy. Two alarms email the alert topic (`infra/alerts.tf`): **deploys are failing** (no run ended well for 15 minutes), and **the deployer stopped reporting** (no heartbeat for an hour: the VM, Docker or the timer is down). The same post carries `keycloak_up`, whether Keycloak is up (see [Keycloak down](#keycloak-down)). Migrations aren't undone (ADR 0003).

**When nothing new is released,** each run still checks the running release is whole: every secret file there, every service running. A reboot empties `/run`, and so `SECRETS_DIR`, and Docker can't restart a service whose secret is gone. So the first run after a reboot (the timer runs two minutes after boot) redeploys the running release: it writes the secrets again and starts each service, without the migrations, which are already applied.

```sh
deployer.sh                 # deploy namuroh-release:main, if it isn't running
deployer.sh deploy REF      # deploy that record (a tag or @sha256:...), verified like any other
deployer.sh rollback        # redeploy the record before the current one, without its migrations (#93)
deployer.sh rollback --accept-newer-schema   # the same, when the schema is ahead of it
```

**After a rollback,** the timer holds there while `main` is still the release rolled back from, and deploys the next newer one. See [Rolling back](#rolling-back).

**Its state** is in `STATE_DIR`: `current`, `previous`, and each one's rendered files under `records/`.

### Settings

`/etc/namuroh/deployer.env` (or `DEPLOYER_ENV`), written by the VM's setup script (#126):

| Setting | What |
|---|---|
| `REGISTRY` | `ghcr.io/mk-imagine` |
| `PUBLIC_KEY` | `cosign.pub`'s path on the VM |
| `STATE_DIR` | Where it keeps what it runs, such as `/var/lib/namuroh-deployer`, on the boot volume |
| `DATA_STATE_DIR` | Where the restore drill's times go, on the data volume so they outlive the VM: `/data/namuroh-deployer` (#165) |
| `SECRETS_DIR` | The in-memory folder for secrets, such as `/run/namuroh/secrets` |
| `SETTINGS_FILE` | Production's settings for its compose file, `NAME=value` lines (Docker's `--env-file` format), such as the database's connection string and the site's names. No secrets: they go in Vault |
| `SECRET_SOURCE` | `vault`; or `dir:PATH`, a folder of files (tests) |
| `VAULT_ID`, `OCI_REGION` | The vault's OCID, and its region |
| `COMPARTMENT_ID` | Where the heartbeat goes (below); unset, no heartbeat. `HEARTBEAT_FILE` collects them in a file instead, `NAME VALUE` lines (tests) |
| `REGISTRY_USER` | The account for the registry's sign-in; its token is the Vault secret `deployer-registry-token`, which no container ever gets. Unset: no sign-in (tests) |
| `PROJECT` | The Compose project, `namuroh` by default |
| `METADATA_HOST`, `METADATA_PORT` | The endpoint no container may reach: `169.254.169.254`, `80` |
| `FIREWALL_RULES` | The VM's rules for its containers, `/etc/namuroh/docker-user.rules`, which say whether the egress rules are in (step 5) |
| `EGRESS_HOST`, `EGRESS_PORT` | What step 5 tries to reach outside: the registry's host, `443` |
| `RUN_DIR` | Where each run's scratch space goes, `/run` by default: the registry sign-in stays in memory |
| `INSTALL_LINK`, `VERSIONS_DIR` | `/opt/namuroh`, a link to the installed version of the deployer's files in `/opt/namuroh-deployer/versions` (#233). Unset (tests): a run installs nothing, and posts no `deployer_files_ok` |
| `UNIT_DIR`, `SYSTEMCTL` | Where the release's units go, `/etc/systemd/system`, and `systemctl` (tests replace both) |
| `TRIAL_RUNS` | `launch.sh`'s count of failed runs before it falls back, 3 |

The images it uses itself are pinned by digest in `deployer.sh`: Docker's CLI with Compose (the sandbox), busybox (step 5's checks), and Oracle's CLI (Vault, on the host's network, which the firewall rule leaves alone). Dependabot doesn't read those pins, so they're updated by hand.

### Tests

```sh
python3 -m unittest discover -s deploy/deployer -p 'test_*.py'   # the allowlist, the record's images, the drill's comparisons, the keep-alive's retries, the locked-down check
deploy/deployer/test.sh                                          # 285 checks
```

`test.sh` runs the real `deployer.sh` against real release records (`tools/release/record.sh`), signed with throwaway keys, in a throwaway registry, with stand-in images that log each step they're asked to do. It checks:
- **A first deploy:** it runs in order, the secret arrives as a file, and the next run finds nothing to do.
- **A changed service:** only that service restarts.
- **Rollback:** over a newer schema it stops, naming the migrations the older release lacks, unless told to accept them, and posts no heartbeat (#164). It skips the migrations, which the older runner would refuse, and the timer holds after it. The same release deployed as an ordinary deploy is refused at the migrations, and a newer release ends the hold.
- **A probe that can't run:** refused, like a reachable endpoint.
- **A reboot:** every container stopped and every secret file gone. The next run repairs the running release, without its migrations.
- **A secret's version** (#169): the migrations get a secret and its version number together. After a new version, a deploy of the running record hands both over, new, running only the migrations and the realm. A version that isn't a number is refused, the value left as it was.
- **Keycloak** (#206): a first install backs up nothing. An upgrade backs up the schema after the migrations, then runs the owner run. A backup that fails or runs out of time stops the deploy before the owner run, Keycloak still running, the same container. A repair of a release an older deployer deployed with Keycloak held back restores what ran, and a deploy of that record then upgrades. A Keycloak older than its schema is kept as it runs, also across a deploy of the running record. A rebuild at the schema's version runs the owner run, with no backup.
- **Refusals,** each leaving everything as it was: a record signed with another key, privileged mode, and a reachable metadata endpoint.
- **Port 443** (ADR 0021), in the order production meets it: a release with ways out deploys before the VM has the egress rules, saying what it didn't check. With the rules in, a deploy goes on when the ways out alone reach a stand-in for the registry, and is refused, nothing run, when another network reaches it or a way out doesn't. A release with no way out, and a rollback to one, are refused until the rules are taken out. The rules are `infra/host/metadata-block.sh`'s own.
- **`keycloak_up`** (#175): 1 while Keycloak runs and passes its healthcheck; 0 when its healthcheck fails (its stand-in's readiness file removed), and when it's stopped and the run fails before it could start it; nothing from a pass that finds the lock taken while Keycloak is stopped, as during an owner run. The next run starts a stopped Keycloak again, and posts 1.
- **The deployer's own files** (#233), run through `launch.sh` from a link, as on the VM: a record with new ones installs them by one rename, keeping the version before, writes a new unit and enables its new timer, and the next run is the new version's. A record signed with another key installs nothing. A signed record with an altered file, a key, a path out of the deployer's folders, or a `release.json` naming other files, deploys but installs nothing, the release key unchanged. After a fallback, `deployer_files_ok` is 0. A new `deployer.sh` that doesn't parse, or fails its self-test, is never installed, with nothing left half-staged. One that passes both and then fails three runs is rolled back by `launch.sh`, its units with it, and isn't installed again. A fixed release then installs.
- **A rollback and the deployer's own files** (#260), run at the link as the runbook does: a rollback refused at its schema check, and one that fails after it, leave the deployer's files and their units as they were, and the next run finds them the running record's (`deployer_files_ok` 1). One that goes through installs the older record's files, and the next run ends their trial. An ordinary deploy still installs first: a record that only its own deployer files can deploy (its compose file asks for a setting only its `plan.py` allows) fails once, at the allowlist, and the next run, the new version's, deploys it.
- **The lock taken** (#164): the timer's pass through `launch.sh` skips and ends well, posting nothing. During a new version's trial it counts for nothing, neither a failure nor the trial's end, and the failures around it still count. A command given to `launch.sh` exits 75: it wasn't done.

Two copies of `test.sh` can run at once on one host (#254): the stand-in registry opens no debug port, and moves to another random port when its first is taken. A registry that doesn't answer stops the test before any check, with its log.

`check-release.sh` renders `release/compose.yaml` in the deployer's sandbox, with made-up digests and settings, and runs the allowlist on it. It also checks that every secret it names is in `infra/vault.tf`'s `vm_secret_names`, which the VM's policy allows. Then it renders the local stack's `compose.yaml` the same way, and `hardening.py` checks that every service in either file is locked down, the two files alike (#251), with the same memory limits, and that both give the gateway the same `SERVICES` and `PUBLIC_READS`, so what the browser test finds public is what production makes public. It also checks that each service in production's file takes only its own runtime secret, and who has a way out (ADR 0021): only the services its `WAYS_OUT` list names, with the reason, join `front` or `exit`, whose addresses are those the firewall lets out; each egress proxy's own network is internal and holds it and its one service; and each service's `FEED_URL`, and each proxy's `PATHS`, are the same in both files. It prints the plan.

CI's `deployer` job runs all three, the backup check's, the drill's and the keep-alive's offline tests, and shellchecks those scripts, on PRs that touch `deploy/`, `tools/release/`, `infra/vault.tf`, `infra/database.tf`, `infra/alerts.tf`, `infra/host/metadata-block.sh` or the local stack's `compose.yaml`.

## The deployer's own files

**Each release record carries them** (#233): the files `deployer/files.txt` lists, in the record's `deployer/` folder, signed with it. That's `deployer.sh`, `plan.py`, `self-install.sh`, the drill's, the backups' check's and the keep-alive's scripts and units, and the release tools the deployer verifies with. `release.json` names their version: the SHA-256 of their `files.sha256` (`tools/release/deployer-files.sh`). A change to any of them publishes a record (`tools/release/changed.py`). So the deploy that brings a migration also brings the drill that understands it.

**A deploy installs them,** after it verifies the record and before its deploy steps, with the running version's own `self-install.sh`. So a deploy that fails later still brings them: the timer tries `main`'s record again, and the next run is theirs. A record that only the new files can deploy, such as one a widened allowlist lets through, fails once and deploys at the next run. It:
1. checks them: exactly the files `files.sha256` lists, each matching, each a path in `deploy/deployer/` or `tools/release/`, no key, and nothing only `send-deployer.sh` installs;
2. stages them whole in `/opt/namuroh-deployer/versions/.new.*`, and checks each script parses (`sh -n` or `bash -n`) and each Python file; then the new `deployer.sh self-test` must pass;
3. points `/opt/namuroh` at `/opt/namuroh-deployer/versions/<version>` by one rename, so every file switches at once, and keeps the version before;
4. writes the release's units that changed to `/etc/systemd/system`, runs `systemctl daemon-reload`, and enables and starts a new timer. A unit the release dropped is named in the log, to remove by hand.

**The run that installs keeps its own files to the end:** each script finds its folder by its real path, not the link. The next run, five minutes later, is the new version's. So is the next drill, backup check and keep-alive. A refusal doesn't stop the deploy: the installed files stay, and the log says why.

**A new version is on trial** (`/var/lib/namuroh-deployer/self/trial`) until a run of it verifies a record or ends well. If it fails 3 runs in a row first, `launch.sh` points `/opt/namuroh` back at the version before, under the deploy lock, and lists the failed version in `self/bad`. A pass that finds another deploy holding the lock counts for nothing: it neither fails nor ends the trial. The deployer won't install that version again; a newer release brings another. To try it again, remove its line from `self/bad`. A repair after a reboot installs nothing.

**A rollback** (`deployer.sh rollback`) installs the older record's files too, as it brings back the rest of that record, but only at its end, once that record runs (#260). A rollback that stops, refused at its schema check or failed after it, leaves them as they were, with the newer record still running. No timer run tries a rollback again: each finds the newer record up to date. So files a stopped rollback had installed would stay the older release's under the newer one until the next release.

**`deployer_files_ok`,** posted with every heartbeat, is 1 when the installed version is the one the running record carries, and 0 otherwise. The log says which versions differ. The alarm "the deployer's files aren't the running release's" (`infra/alerts.tf`) fires after an hour of 0s. Causes: a refused install, a fallback, `send-deployer.sh` from another commit, or a running record from before #233, which carries none. To install the running record's files again, run `sudo /opt/namuroh/deploy/deployer/deployer.sh deploy <the running record>`.

**What a release never installs,** so only `infra/client/send-deployer.sh` (and `infra/host/install-deployer.sh`, which it runs) does:
- **the release key's public half,** `/etc/namuroh/cosign.pub`: the trust root. A release must never change the key that verifies releases, so a new key is always a manual step. The deployer also refuses to install if `PUBLIC_KEY` is inside the files a release installs;
- **`launch.sh`, and the deployer's own unit and timer:** what runs the deployer and falls back. A broken release can't break its own fallback;
- **the settings,** `/etc/namuroh/deployer.env` and `settings.env`;
- **`install-deployer.sh` itself,** and the VM's setup scripts in `infra/host/`.

The registry token stays in Vault (`deployer-registry-token`), set by hand (ADR 0013).

**When `send-deployer.sh` is needed:**
- the first install, on a new or rebuilt VM;
- **once after #233 merges**, to bring the layout (`/opt/namuroh` as a link), `launch.sh` and the deployer's new unit; until then the old deployer deploys but installs nothing;
- a new release key, or a change to `launch.sh`, the deployer's own unit or timer, `install-deployer.sh`, or a setting;
- an emergency: the deployer can't verify or install a record, or a fix must reach the VM before a release can. Send from a clean `main`. A checkout other than the running record's commit keeps `deployer_files_ok` at 0 until the next record deploys.

`send-deployer.sh` installs the same version a record of that commit would, and takes it off trial and out of `self/bad`: an install by hand is deliberate.

## The restore drill

On the 2nd of each month at 5:00 am Pacific, `namuroh-drill.timer` runs `drill.sh` as root on the VM (ADR 0009, #51). It:
1. deletes any database an earlier run left in `namuroh-drill`;
2. creates one there: Always Free, production's version, TLS, admitting only the VM, with a random ADMIN password that's never stored;
3. restores the newest nightly backup into it as a real restore would (ADR 0009, #52): the release's runner applies the admin folder alone, with the backup job off (`drill.py fetch`, in the release's `migrate` image), then the import, with exactly the dump password's version the dump names in its `<name>.version` (#169), read from Vault by its number. A dump made before #169 names none: the drill tries the current version, and says so. It compares the copy with the fingerprint the backup took, signs in as whoami's runtime user and writes a row, and as the pages service's, reads its pages and writes one, uncommitted, and as quake watch's, reads its quakes and feed state and updates the latter, uncommitted, and as the lottery's, reads its rules, updates its feed state and adds a jackpot, uncommitted, and is refused a write to the rules, a lock on them, a delete of a jackpot and any use of its migration history (ADR 0025), quake watch's and the lottery's object grants matching the backup's; and last checks that a full migration run finds nothing to apply (`drill.py restore`);
4. runs the release's Keycloak on the copy, validate only, and signs the realm's `drill` user in through it. Production's realm keeps `drill` disabled and without a password. Only the copy enables it, with a password made for the run and a temporary password-login client. The token's `namuroh_uid` must be `drill`'s ID, and the copy's signing keys production's (`drill.py keycloak`);
5. removes its work folder, in `/run/namuroh-drill`, with every secret it read, before anything that can wait, so a run systemd stops (SIGTERM, then SIGKILL 90 s later) leaves none behind; then deletes the database, pass or fail, and posts `drill_ok` (1 or 0). A database still in `namuroh-drill` after that fails the run, since it takes the one slot the next drill needs; so does one an earlier run left that won't delete. A run killed outright (the OOM killer, or `systemctl kill -s KILL`) runs no cleanup of its own, but systemd removes `/run/namuroh-drill`, the unit's runtime folder, however the run ends (`RuntimeDirectory=`).

**What its containers get.** The secrets stay root's, in a folder only root can change, as the deployer's do (ADR 0013). Each check's container gets only the files it reads (`drill.py inputs`), each alone and read-only, and `out/` for its results: the one folder any container writes. Keycloak gets its password the same way. Root reads one file a container wrote, the dump's label, and never through a link. So no container can change what root later reads or writes.

On a pass it records the time in `/data/namuroh-deployer/drill-passed`, on the data volume, so a rebuilt VM keeps it (#165). The hourly backup check posts its age as `drill_age_days`, or the age since the first install (`drill-installed`, beside it) before the first pass. That folder missing means the data volume isn't mounted: the drill then fails at its start, and the check posts 9999 rather than an age counted from anything else. Every run also records its result, 1 or 0, in `drill-result` beside them, and the hourly check posts it as `drill_last_ok` until the next run. Alarms (`infra/drill.tf`): **"the restore drill failed"**, on `drill_last_ok`, fires at the first hourly check after a failing drill and **stays firing until a drill passes**, clearing within two hours of the pass; and "no passing restore drill in 35 days". `drill_ok`, which the drill posts once a run, is history only: an alarm on it cleared itself an hour after a failure (2026-12-18).

To run one now, and follow it:
```sh
ssh namuroh 'sudo systemctl start --no-block namuroh-drill && sudo journalctl -u namuroh-drill -f'
```
A drill takes the second Always Free slot for its run, about 10 to 20 minutes. A real restore into a fresh database deletes any database in `namuroh-drill` first (ADR 0009).

**After a deploy that adds a schema,** the first drill needs a nightly dump taken after it. The drill's admin folder makes the new schema's users, and an older dump's fingerprint doesn't have them, so the copy doesn't match and the drill fails.

## Rotating the dump password

Every dump is encrypted with the dump password (ADR 0009, #57), and only the password it was made with opens it. So a rotation keeps each old password for as long as its dumps are kept, and each dump names the version that made it (#169).

**Where the password lives:**
- **Vault's `db-backup-dump`,** each version a password, numbered.
- **The table `db_backup.backup_secret`,** one row a password, with its Vault version number. The nightly job encrypts with the newest row (`migrations/_admin/031`), never with Vault.
- **The password manager,** one entry a version, by its number, for restores without Vault.

**How a new version reaches the job.** At every deploy the deployer reads `db-backup-dump` and its version number in one read, and hands both to the migration runner (`db-backup-dump.version`). After the migrations, the runner adds them as a new row when the newest row's version differs (`tools/migrate/migrate.py`). So a rotation is a new Vault version, then a deploy, with no migration and no order to get wrong. A fresh database (a restore, the drill, CI, the local stack) gets the same: 019's first row, with no version, then the current version's row. A rollback runs no migrations, so it stores nothing.

**How a dump names its version.** The job records the newest row's version in `backup_log.password_version`, and uploads it beside the dump as `<name>.version`, the number alone, before the dump itself. The drill reads it and fetches exactly that version from Vault (`--version-number`), so it opens any dump, across a rotation. A dump made before #169 has no `.version`: the drill tries the current version and says so. A dump the job made while the newest row had no version is unlabeled too, and its `backup_log` outcome says `unlabeled`.

**To rotate:**
1. **Make the new password** on the Mac, letters and digits only, up to 128 characters (019 puts the current one inside a SQL string on a fresh database; the column holds 128):
   ```sh
   openssl rand -hex 32
   ```
2. **Keep it in the password manager first,** as a new entry beside the old: `db-backup-dump`, its Vault version number (one more than the current one), and the date.
3. **Add it to Vault as a new current version.** In the console: the vault `namuroh-secrets`, the secret `db-backup-dump`, **Create Secret Version**, plain text, the new password. The previous version stays, as "previous" and then "deprecated", readable by its number. Always Free allows 40 versions of each secret (ADR 0013).
4. **Deploy.** The next release's deploy stores it. To store it now, redeploy the running record over WireGuard (`infra/README.md`, "Admin access"):
   ```sh
   sudo sh -c '/opt/namuroh/deploy/deployer/deployer.sh deploy "$(cat /var/lib/namuroh-deployer/current)"'
   ```
   It runs the migrations, which print `stored the dump password, version <n>, for the backup job`, and the realm; no service restarts. From the next nightly job on, each dump names version `<n>`.
5. **Check, after the next nightly,** that its dump names the new version: in the console, bucket `namuroh-backups`, `nightly/`, the newest `<name>.version` holds `<n>`. The next drill opens it with that version; to run one now, see [The restore drill](#the-restore-drill).

**To undo,** promote the previous version back in Vault (ADR 0013), then deploy as in step 4. Its version differs from the newest row's, so it's stored again, and the job follows it. Dumps made in between still name the version that made them.

**How long to keep an old version.** Until its last dump has left the bucket. Its last dump is the night before the first new one: under `nightly/` for 30 days and, if it was that month's first, under `monthly/` for 365 (`infra/storage.tf`). So keep the old version in Vault and its password manager entry at least 366 days past the first new dump. Before deleting either, check in the console (bucket `namuroh-backups`, `monthly/`) that no `.version` there names it, and that no dump there older than #169 lacks a `.version`. Nothing needs it sooner, and a version never deleted costs nothing while there are fewer than 40. The old rows in `db_backup.backup_secret` stay: the job reads only the newest, and a restore into a fresh database brings back only the current one.

**Restoring an older dump.** Read its `<name>.version` beside it in the bucket, and take that version from Vault by its number, or from the password manager. A dump made before #169 has no `.version`: it was made with the newest version whose first dump is at or before it, by the dates in the password manager. A wrong password fails at once with `ORA-39176` and changes nothing.

**After a leak** of the dump password, rotate at once. The dumps already made stay readable with the leaked one, for anyone who can also read the bucket, until they leave it: the database can't delete them, and neither can the VM.

## The keep-alive

Always Free stops a database after 7 days without activity (ADR 0001). Daily at 10:00 am Pacific, `namuroh-keepalive.timer` runs `keepalive.sh` as root on the VM (#90). It reads `keepalive`'s password from Vault (`db-keepalive`) and runs `keepalive.py` in the release's `migrate` image, which signs in as `keepalive` and runs `select 1 from dual`. The password reaches the container on stdin only. A refused or dropped connection is retried for about 7 minutes (ADR 0010); a wrong password or a locked account isn't. The run posts `keepalive_ok` (1 or 0).

The admin folder makes `keepalive` (`migrations/_admin/027`), on the profile `one_session`: one session, a password that never expires or locks. It can only sign in.

On a pass it records the time in `/var/lib/namuroh-deployer/keepalive-passed`. The hourly backup check posts its age as `keepalive_age_hours`, or the age since the install before the first pass. Alarms: "the database keep-alive failed", and "no passing keep-alive in 2 days" (`infra/alerts.tf`). Oracle's own stop reminder, 48 hours before a stop, also reaches the alert topic.

To run one now, and follow it:
```sh
ssh namuroh 'sudo systemctl start namuroh-keepalive; sudo journalctl -u namuroh-keepalive -n 20'
```

## The database's sessions and storage

Nothing on the VM reports them: Oracle posts its own metrics for the database, and three alarms read them (`infra/alerts.tf`, #64). **The database is running out of sessions** fires after 10 minutes above 24 of Always Free's 30 (ADR 0010): fewer than the 6 free the nightly backup waits for. **The database's session count stopped reporting** fires after an hour without that metric. **The database is over 80% full** fires above 16 GB of the 20. Each email says what to query as ADMIN.

## Rolling back

A rollback redeploys the release that ran before the current one (#93). It's for a release that broke something a fix can't reach soon. It's not for bad data: a rollback changes only which images run.

**To roll back,** sign in to the VM over WireGuard (`infra/README.md`, "Admin access"), then:

```sh
sudo /opt/namuroh/deploy/deployer/deployer.sh rollback
```

It verifies the earlier record and its images like any deploy. Then it asks the earlier release's migration runner which migrations the database has that it doesn't (`migrate ahead`). If there are any, it names them and stops: the older code would run against those changes. That stop is a refusal, not a failure, so it posts no heartbeat (#164), and it leaves the deployer's own files as they were (#260). If it can, run it again with `--accept-newer-schema`. Then it deploys the earlier release in order, apart from the migrations, and, once that release runs, installs its deployer files ([The deployer's own files](#the-deployers-own-files)). It prints `running <record> (commit <sha>)` when it's done. **Past the release that brought the egress proxies,** it's refused while the VM has the egress rules: [take them out](#the-egress-rules) first. A failure stops it partway, as any deploy does; then run it again, or deploy a named record (below). A second try runs on the same deployer, since the older release's deployer files come only once a rollback goes through. If that deployer can't deploy the older record, `send-deployer.sh` from the older release's commit installs the older deployer by hand.

**What a rollback doesn't undo:**
- **Data.** Restoring a schema from its backup, the data with it, is a separate step for when the data itself must go back, losing every write since. It comes with the backups (#94).
- **The migrations.** They're forward-only (ADR 0003), so a rollback doesn't run them. The older runner would refuse anyway: the schema holds migrations its files don't have. The older release runs on the newer schema, so a rollback works only when it can.
  - An additive migration, such as a new table or a new column with a default, is fine.
  - A dropped or renamed column isn't: roll forward with a fix instead.
- **Keycloak's schema.** Keycloak can't run an older version against a newer schema, so if the release rolled back from upgraded Keycloak, the deployer keeps the newer Keycloak and keycloak-config, and says so. To take Keycloak back too, restore its pre-upgrade backup first: [Rolling back a Keycloak upgrade](#rolling-back-a-keycloak-upgrade).
- **Secrets.** They're read from Vault's current versions at every deploy. A rotation is undone in Vault (ADR 0013), not by a rollback. The dump password's is undone in Vault, then by an ordinary deploy, since a rollback runs no migrations (see [Rotating the dump password](#rotating-the-dump-password)).

The realm does go back: keycloak-config applies the older release's realm file.

**Afterward,** the timer holds on the rolled-back release while `main` is still the release rolled back from, so the next run doesn't undo the rollback. Merging a fix publishes a newer record, which the timer deploys as usual, ending the hold.

**Going forward again by hand,** to the release rolled back from, or to any earlier one, by its record:

```sh
sudo /opt/namuroh/deploy/deployer/deployer.sh deploy ghcr.io/mk-imagine/namuroh-release:main
sudo /opt/namuroh/deploy/deployer/deployer.sh deploy ghcr.io/mk-imagine/namuroh-release:sha-<commit>
```

Each Release run's summary names its record, and each record is tagged `sha-<commit>`. An ordinary deploy runs the migrations, so it can't go back past a migration; that's what `rollback` is for.

**Running `rollback` twice** goes back to where it started: the record before is then the one rolled back from.

## Upgrading Keycloak

A Keycloak upgrade (ADR 0004) changes its schema in the owner run, and Keycloak can't run an older version on the newer schema. So before the owner run the deployer backs up Keycloak's schema (#206), and rolling back the upgrade means restoring that backup.

**When:** the record's Keycloak image is newer, by its `org.opencontainers.image.version` label, than the version its schema records. A first install (no schema yet) and a rebuild at the same version back up nothing. A repair (after a reboot) never upgrades: it restores what ran, and the next deploy upgrades.

**The backup** runs after the migrations, while Keycloak still runs. The release's runner (`migrate pre-upgrade-backup`) makes a one-off scheduler job owned by `db_backup`, which runs the nightly's own procedure (`migrations/_admin/033`) with:
- Keycloak's schema and its runtime user alone (`SVC_KEYCLOAK`, `SVC_KEYCLOAK_APP`), as of one SCN, with a fingerprint of those alone;
- encrypted and compressed with the dump password, its version beside it, as every nightly dump (ADR 0009, #169);
- uploaded under `pre-upgrade/`, as `keycloak-<schema's version>-<time>`: `.dmp`, `.log`, `.json` (the fingerprint) and `.version`;
- the run lock and the free-sessions check (6 free), as the nightly takes them, so it never overlaps a migration or the nightly. Not now means a failure at once, not a retry in 15 minutes: the deploy fails, and the next run, five minutes later, tries again.

The runner waits up to 10 minutes for the job (about 85 s for the nightly at today's size). Then it checks: the outcome is `done`, labeled, with a fingerprint; the fingerprint holds Keycloak's schema and its two users, and nothing else; Data Pump's log, read back from the bucket, says it completed, with the users and every table the fingerprint names; the fingerprint and version read back from the bucket are the ones in `backup_log`; and the dump is there.

**Any failure stops the deploy there,** before the owner run: Keycloak runs as it was, the other services too, and the migrations stay applied. The deployer says why, posts `deploy_ok` 0, and tries again at its next run. A wait that ran out leaves the job running: its outcome lands in `db_backup.backup_log` under the name the message gives.

**Kept** 90 days under `pre-upgrade/` (`backup_pre_upgrade_days`, `infra/storage.tf`), well inside the dump password's year (see [Rotating the dump password](#rotating-the-dump-password)). The hourly backup check ignores `pre-upgrade/`: it watches the nightly job.

**To find one:**
```sql
select name, started, finished, outcome, password_version from db_backup.backup_log
 where name like 'keycloak-%' order by started desc;
```

### Rolling back a Keycloak upgrade

Restore the pre-upgrade backup in place (ADR 0009, "In place, one service"), then go back to the release before. Everything Keycloak stored since the backup is lost: new users, changed passwords, sessions. Production's step-by-step runbook is #184; the outline:

1. **Stop the deployer's timer and Keycloak,** so nothing starts Keycloak on a half-restored schema: `sudo systemctl stop namuroh-deployer.timer`, then `docker stop` Keycloak's container. Sign-in is down from here to step 4.
2. **As ADMIN, drop every table `SVC_KEYCLOAK` owns** (`cascade constraints purge`). An import replaces only the tables in the dump; one the upgrade added would stay, and fail the next upgrade's owner run. The user, and its runtime user's grants on the schema, stay.
3. **Import `SVC_KEYCLOAK` alone** from `pre-upgrade/<name>.dmp`, fetched into `DATA_PUMP_DIR` through the resource principal, with the dump password's version `<name>.version` names, and `TABLE_EXISTS_ACTION=REPLACE`. Expected: `ORA-31684` (the user exists), and on Autonomous Database `ORA-39111`. Compare the schema with `<name>.json`: `db_backup.fingerprint(null, 'SVC_KEYCLOAK,SVC_KEYCLOAK_APP')`. `migrate keycloak-version` now says the old version.
4. **Go back to the release before** (`deployer.sh rollback`): its Keycloak matches the schema, so it runs its owner run, then Keycloak, with no backup. Then start the timer again, and revert the upgrade's PR, so `main` doesn't upgrade again.

Tested on Oracle Free (#206): with a stand-in schema in `tools/migrate/backup_check.py`; and once by hand with real Keycloak, 26.8.2 backed up (92 s), upgraded to 26.8.3, then rolled back: 102 tables dropped and imported in 60 s, `ORA-31684` alone, the fingerprint matched, a user written after the backup gone, and 26.8.2 ran on it with every sign-in check passing and no index warning. Autonomous Database isn't tested yet.

## Keycloak's index check

At each start, the runtime Keycloak compares its schema's indexes with its changelogs, in the background, and logs a warning for an index that's missing (`Missing database index`) or invalid (`Invalid database index`), or when it can't check (`Unable to check for missing database indexes`). It never creates one: with `migration-strategy=validate` it can't, and the owner run turns that off (ADR 0004, #142). A pass logs nothing, and nothing says when the check ended.

So the hourly backup check (`backup-age.sh`) reads the running Keycloak's log since its start for those warnings, and posts `keycloak_indexes_ok`: 0 on any, 1 on none. A 0 stays for that start, in `STATE_DIR/keycloak-indexes`, even once the warning rotates out of Docker's log; the next start checks again. A check still running reads 1 until the next hour. With no running Keycloak, as during a deploy's owner run, it posts nothing. The alarm **Keycloak's index check failed** (`infra/alerts.tf`) fires on a 0; the backup check's own absence alarm covers it going silent. A deploy never fails on it.

The owner run's own "Unable to check for missing database indexes" is expected and harmless: the run stops Keycloak under the check (`services/keycloak/README.md`). It isn't in the runtime Keycloak's log.

To see the warnings, over WireGuard:
```sh
ssh namuroh 'sudo docker logs namuroh-keycloak-1 2>&1 | grep "database index"'
```

## Keycloak's memory

Keycloak's memory is bounded by its configuration: a 512 MiB heap cap, `MALLOC_ARENA_MAX=2` and a 1400 MiB container limit (ADR 0004). The hourly backup check (`backup-age.sh`) watches it in the running Keycloak (#24), from its metrics on the management port, read with `docker exec` and bash's `/dev/tcp` as the healthcheck does, and from its cgroup, read on the host:

| Metric | What | Alarm (`infra/alerts.tf`) |
|---|---|---|
| `keycloak_heap_live_ratio` | The retained heap (`jvm_gc_live_data_size_bytes`) over the cap (`jvm_gc_max_data_size_bytes`) | **Keycloak's retained heap is near its cap:** above 0.8. ADR 0004 measured at most 165 MiB, 0.32 |
| `keycloak_anon_ratio` | The cgroup's anonymous memory (`memory.stat`'s `anon`) over its limit (`memory.max`) | **Keycloak's memory is near its limit:** above 0.85, 1190 MiB. ADR 0004's worst case is about 920 MiB |
| `oom_kills` | OOM kills in the hour, in the cgroup above Keycloak's (`system.slice`'s `memory.events`), which holds every container and the host's services | **The kernel killed a process for memory:** any |
| `keycloak_restarts` | Docker's restarts of Keycloak in the hour (`RestartCount`): an OOM kill, an exit on `OutOfMemoryError`, or a crash | **Keycloak exited and restarted:** any |
| `keycloak_full_gcs` | Full collections in the hour, apart from those `jcmd` or `System.gc()` ask for | **Keycloak ran a full GC:** any |
| `keycloak_gc_pause_seconds` | Seconds paused for GC in the hour (`jvm_gc_pause_seconds_sum`'s increase) | **Keycloak spends long in GC pauses:** over 60. A whole hour of sign-ins at Keycloak's ceiling pauses it about 13 s |

**Why counts, not samples.** An hourly sample misses a short spike, so the four counts are each hour's increase in a counter that never misses one. Keycloak's own cgroup can't count its OOM kills: the kill ends its one process, and Docker's restart starts a new cgroup at 0, and resets `OOMKilled` too. Micrometer's `jvm_gc_pause_seconds_max` covers only the last few minutes. Each count's last value is kept in `STATE_DIR` (`oom-kills`, `keycloak-restarts`, `keycloak-gc-pause`, `keycloak-full-gcs`). The first run only records them; a new container, or a new start for the GC counts, counts from 0. The two ratios are samples, of values that move slowly.

A value that can't be read is left out, and the check's log says why. With no running Keycloak, none is posted. So **Keycloak's memory stopped reporting**, an absence alarm on `keycloak_heap_live_ratio`, fires about 3 hours after the last: Keycloak is down, or its metrics can't be read. The backup check's own absence alarm covers the check itself.

To see the values now, over WireGuard:
```sh
ssh namuroh 'sudo systemctl start namuroh-backup-check; sudo journalctl -u namuroh-backup-check -n 5'
```

## Keycloak down

Nobody can sign in while Keycloak is down, so every run of the deployer, every 5 minutes or so, posts `keycloak_up` with its heartbeat (#175): 1 when the runtime Keycloak's container is running and its latest healthcheck passed, else 0. The healthcheck is production's compose file's: HTTP 200 from `/health/ready` on the management port, every 5 seconds. The deployer reads its latest result from Docker's health log, not Docker's health status: with the 60 retries Keycloak's start needs, the status turns `unhealthy` only after 5 to 10 minutes of failures.

**Deploys don't raise it.** A deploy's owner run stops Keycloak on purpose, and the deployer holds its lock meanwhile. The value is read at the end of a run, holding that lock, after the deploy or rollback has started Keycloak again; a pass that finds the lock taken posts nothing at all. A deploy that fails with Keycloak stopped posts 0: Keycloak is down.

**A stopped Keycloak is started again** by the next run, which repairs the running release (see [The deployer](#the-deployer)), and then posts 1. So a 0 that lasts means that repair failed, or Keycloak runs but isn't ready.

The alarm **Keycloak is down** (`infra/alerts.tf`) fires when every value in 10 minutes is 0, for 5 minutes: 9 to 16 minutes after Keycloak stops. A lone 0, as from Docker's restart of a Keycloak that crashed, never fires it. It needs no absence alarm of its own: it arrives in the same post as `deploy_ok`, so **the deployer stopped reporting** covers it.

Not covered: the sign-in path through Caddy (the realm's discovery document at `https://AUTH_HOST`), and the other services' health. A stopped gateway, whoami, pages service, renderer, proxy or Redis is started again by the same repair, and a repair that fails raises **deploys are failing**; one that runs but fails its healthcheck raises nothing yet.

To see it now, over WireGuard:
```sh
ssh namuroh 'sudo docker ps -a --filter name=keycloak; sudo journalctl -u namuroh-deployer -n 20 | grep -i keycloak'
```

## Quake watch's data

Quake watch's job fetches USGS's feed every 15 minutes (ADR 0021). If USGS is down, slow or refusing, or changes its format, the service keeps serving what it has, with the time it is as of, so nothing fails where anyone sees it. The hourly backup check (`backup-age.sh`) asks the running quakes container, by its Compose labels, with `docker exec <container> /quakes feed-status`, bounded at 30 seconds. The image has no shell, so it runs the service's binary, which asks the service's loopback-only listener: no database session, no credential. It prints one line, `AGE_HOURS INVALID_RUNS`, posted as:

| Metric | What | Alarm (`infra/alerts.tf`) |
|---|---|---|
| `quakes_age_hours` | Hours since the job last confirmed the data current | **Quake watch's data is stale:** over 2, so 2 to 3 hours after the last good run |
| `quakes_invalid_runs` | Runs in a row whose body failed validation; nothing is written meanwhile | **USGS's feed fails validation:** more than 2, so 35 to 95 minutes after the first bad body |

With no running quakes container, or an answer that fails (the service exits 1 when it can't say yet, as just after a start) or isn't that line, neither is posted, and the check's log says why; a deploy's restart misses an hour at most. So **quake watch stopped reporting**, an absence alarm on `quakes_age_hours`, fires about 3 hours after the last: the service is down, or doesn't answer. The backup check's own absence alarm covers the check itself.

To see the values now, over WireGuard:
```sh
ssh namuroh 'sudo docker exec namuroh-quakes-1 /quakes feed-status; sudo docker logs namuroh-quakes-1 2>&1 | grep -E "fetch|feed" | tail'
```

After a deploy, the public list answers with no session: three quakes, `as_of` set, and `Cache-Control: public, max-age=60`. Any other path of the service, signed out, is the gateway's 401.
```sh
curl -si 'https://namuroh.com/api/quakes/recent?limit=3'
curl -s -o /dev/null -w '%{http_code}\n' https://namuroh.com/api/quakes/places   # 401
```

## The certificates

Caddy gets and renews the three names' certificates by itself (ADR 0014), so a renewal that fails shows nowhere until browsers refuse the site. The hourly backup check (`backup-age.sh`) asks the proxy on the VM, at `127.0.0.1:443`, by each name: `SITE_HOST`, `www.SITE_HOST` and `AUTH_HOST`. It's a TLS handshake checked against the VM's trusted CAs, as a browser's is, with no request after it, so it sees what a visitor gets. It posts one value, for the worst of the three:

| Metric | What | Alarm (`infra/alerts.tf`) |
|---|---|---|
| `certificate_left_ratio` | The share of its lifetime left, 1 when new. 0 for a certificate that's expired, not valid for its name, from a CA the VM doesn't trust or any but Let's Encrypt, or when the proxy has none for the name | **A certificate is close to expiry:** below 0.25 |

**Why a quarter.** Caddy renews at a third left, and tries a failed renewal again, up to 6 hours apart. So a quarter means days of failures, never a normal renewal: 7.5 days of them on a 90-day certificate, with 22 days left. It's a share because Let's Encrypt is shortening its lifetimes, to 64 days from 2027-02-10 and 45 from 2028-02-16: the alarm then leaves 16 days, and 11 (ADR 0014).

If the proxy doesn't answer for one of the names, nothing is posted, even with the others healthy, and the check's log says why; a deploy's restart misses an hour at most. So **the certificates stopped reporting**, an absence alarm on the same metric, fires about 3 hours after the last value: the proxy is down, and the site with it.

**When either fires,** in this order, over WireGuard:
1. **Which name, and why.** The check's log has a line for each name:
   ```sh
   ssh namuroh 'sudo systemctl start namuroh-backup-check; sudo journalctl -u namuroh-backup-check -n 30 | grep certificate'
   ```
   "Of its lifetime left": the renewals fail, go on to 2. "Can't ask": the proxy is down, so `sudo docker ps -a --filter name=proxy` and its log. "None a visitor accepts" or "not Let's Encrypt": if it has expired, go on to 2; if not, the proxy serves the wrong certificate, or has none, so look at what the last deploy changed (`SITE_HOST`, `AUTH_HOST`, `TLS_MODE`, the `proxy-data` volume).
2. **What Caddy says.** It logs each try, and what Let's Encrypt answered:
   ```sh
   ssh namuroh 'sudo docker logs --since 24h namuroh-proxy-1 2>&1 | grep "\"logger\":\"tls" | tail -20'
   ```
3. **Can the proxy reach Let's Encrypt?** A timeout or a failed lookup in that log says no. Then the cause is on the way out: the VM's firewall, or a limit on which containers may reach the internet.
   ```sh
   ssh namuroh 'sudo docker exec namuroh-proxy-1 wget -T 10 -qO- https://acme-v02.api.letsencrypt.org/directory'
   ```
   If the VM itself can't reach it either, see whether Let's Encrypt is down: <https://letsencrypt.status.io>.
4. **Can Let's Encrypt reach the proxy?** A failed challenge in the log says no. It needs port 80 or 443 open from anywhere (`infra/network.tf`), each name's A record on the reserved IP, and the CAA record as ADR 0014 lists it: `dig +short A <name> @ns1.dyna-ns.net`, `dig +short CAA namuroh.com @ns1.dyna-ns.net`.
5. **Does it say `rateLimited`?** Then wait until the time it gives. Don't restart the proxy to hurry it: each start tries again at once, and counts.
6. **Once the cause is fixed,** `sudo docker restart namuroh-proxy-1` makes Caddy try at once rather than within 6 hours; the site is away for a few seconds. Then run step 1 again: the share is near 1. The alarm clears within about two hours.

## The lottery calculator

The lottery calculator reads its rules from the database before it listens (`services/lottery/README.md`). If it can't within 60 s it exits, and its restart policy starts it again. A deploy that meets this waits about 5 minutes, then fails there. By then the services before it in the deploy's order, the gateway among them, run the new release, and those after it, quake watch and whoami, still the old one. `/api/lottery/` answers 502, and nothing else changes for a visitor. Each later run tries again, and "deploys are failing" fires.

**A deploy stopped there isn't the running release,** so `rollback` is the wrong tool: it goes to the release before the last good one, and the next run tries `main` again. Merge a fix, or a revert, whose release takes the service and its routes out again. Once the lottery's release has gone through, a rollback works as any other (see [Rolling back](#rolling-back)), and removes the service.

After a deploy, its reads answer with no session: 200 and `Cache-Control: public, max-age=300`, or `no-store` with an `income` other than 0. Any other path of the service, signed out, is the gateway's 401.
```sh
curl -s https://namuroh.com/lottery | grep -o 'Why a lottery ticket loses money'   # its screen's own file
api=https://namuroh.com/api/lottery/games
curl -s "${api%/games}/current"; echo   # {"source":"California Lottery","games":[]}, until its switch is on
for path in "" /powerball "/powerball/value?jackpot=1000000000" /powerball/curve "/powerball/payout?jackpot=1000000000" "/powerball/value?jackpot=1000000000&income=1"; do
  curl -s -o /dev/null -w "%{http_code} %header{cache-control} $path\n" "$api$path"
done
curl -s -o /dev/null -w '%{http_code}\n' "$api/powerball/draws"   # 401
```

Its log says it read them, `"rules read"` with 4 versions, 2 tax tables for each year entered and 2 sales models, and holds no warning. Over WireGuard:
```sh
ssh namuroh 'sudo docker logs namuroh-lottery-1 2>&1 | head; sudo docker stats --no-stream namuroh-lottery-1'
```
Every 10 minutes it reads them again, and it logs only a change or a failure, so a quiet log after that is a good one.

### The current jackpots

A job in the service can read the current jackpots from the California Lottery's JSON once a day, at 10:00 UTC. That's against the site's terms, so it's behind a switch, `FEED` in `deploy/release/compose.yaml`, which says `off`: ADR 0025, section 5, lists what comes first. Turning it on or off is a pull request and a deploy, which restarts the lottery alone. With it off nothing is asked, and `/current` has no games.

**It stops by itself** at the first refusal, block or answer it can't trust, and asks nothing more, through restarts and deploys, until a person clears it. `/current` keeps the last good jackpots.

**Three alarms watch it** (`infra/alerts.tf`; ADR 0025, section 6). The hourly backup check (`backup-age.sh`) asks the running lottery container as it does quake watch's, with `docker exec <container> python -P -m lottery feed-status`, bounded at 30 seconds: no database session, no credential. It prints one line, `FEED AGE_HOURS STOPPED`, posted as:

| Metric | What | Alarm |
|---|---|---|
| `lottery_age_hours` | Hours since a run last read every game's jackpot, or since the service started before the first. 0 with the switch off | **The lottery's jackpots are stale:** over 36, so about 12 hours after a daily run that failed |
| `lottery_stopped` | 1 once the job has stopped itself, until it's cleared. 0 with the switch off | **The lottery's job has stopped itself:** more than 0, so within about an hour |

With no running lottery container, or an answer that fails (the service exits 1 when it can't say yet, as just after a start) or isn't that line, neither is posted, and the check's log says why; a deploy's restart misses an hour at most. So **the lottery calculator stopped reporting**, an absence alarm on `lottery_age_hours`, fires about 3 hours after the last, with the switch on or off.

**When it has stopped itself,** read why before anything else, over WireGuard:
```sh
ssh namuroh 'sudo docker exec namuroh-lottery-1 python -P -m lottery feed-status'   # on 13.4 1: switched on, 13.4 hours old, stopped
ssh namuroh 'sudo docker logs namuroh-lottery-1 2>&1 | grep -E "feed|fetch|jackpot" | tail'
```
- **`status 403: egress: not allowed`** is our own egress proxy's (`services/egress`), not the source's: the job asked for a path that isn't in `lottery-egress`'s `PATHS`, and nothing left the VM. Fix the two together.
- **Any other refusal** (`status 403`, `status 429`, each with its answer's first line if that's text, or a page in the JSON's place) means that the source doesn't want this. Leave it stopped, and decide whether the switch goes off for good. This alarm and the stale one stay on until it does.
- **A changed shape,** or figures that don't fit the game's rules, needs a fix first: `feed.schema.json`, or a migration with the new rules.
- **Then, and only then,** clear it. It says what the stop was, and when the job asks again: within 10 minutes if it hasn't asked since the last 10:00 UTC, or at the next one.
```sh
ssh namuroh 'sudo docker exec namuroh-lottery-1 python -P -m lottery feed-clear'
```

The alarm clears 1 to 2 hours after the stop does. Never clear a stop to quiet the alarm: that asks a source again that may have said no.

**When they're stale,** the same two commands say which it is:
- **`fetch failed`:** the source is down or slow. Nothing to do: the job asks again at the next 10:00 UTC, and no restart makes it ask sooner.
- **`the next jackpot isn't in yet`:** the source hadn't published it at 10:00 UTC. If the next day's run says so too, look at what changed there, in a browser.
- **`not read`, `not started` or `isn't written`:** the database, not the source. The job tries again by itself, within 10 minutes.
- **Stopped:** the age grows while it's stopped, so this alarm follows that one. Go by the stop, above.

**When it stopped reporting,** the service is down or doesn't answer. The check's log says which, then the container's own:
```sh
ssh namuroh 'sudo systemctl start namuroh-backup-check; sudo journalctl -u namuroh-backup-check -n 30 | grep lottery'
ssh namuroh 'sudo docker ps -a --filter name=lottery; sudo docker logs namuroh-lottery-1 2>&1 | tail'
```
The deployer's repair starts a stopped container again, as any service's. One that exits because it can't read its rules is above, at the start of this section.

**Before the switch is first on,** these alarms are applied, and both metrics have points in Metrics Explorer (`infra/README.md`).

**After its first release,** make its package private: `tools/release/README.md`, "Adding an image".

## Keycloak's admin console

The web reaches only the namuroh realm: Caddy answers 404 for Keycloak's admin console, its admin API and the master realm (#141). Keycloak publishes its port on the VM's loopback alone, `127.0.0.1:8081`, and its console's address (`KC_HOSTNAME_ADMIN`) and the master realm's `frontendUrl` (`services/keycloak/realm/production/master.json`) are both `http://localhost:8081`, so the console and its sign-in stay on that address.

**To open it,** with the WireGuard tunnel up (`infra/README.md`, "Admin access"):

```sh
ssh -N -L 8081:127.0.0.1:8081 namuroh
```

then open http://localhost:8081/admin/ and sign in. Port 8081 must be free on the Mac. The master realm locks an account for a while after repeated failed sign-ins (`bruteForceProtected`).

**To close it,** press Ctrl-C in that terminal: it ends at once, open browser connections included. `-N` opens no shell, only the tunnel. Without it, `exit` closes the shell, but ssh then waits for every forwarded connection to close ("Waiting for forwarded connections to terminate..."), and the console's tab keeps some open, so it can hang for minutes. Close the tab first, or press Enter, then `~.` to disconnect at once.

## Unlocking a locked account

The namuroh realm locks an account for a while after 10 failed sign-ins in a row, and longer as failures go on, up to 15 minutes; never for good (ADR 0017; `services/keycloak/README.md`, "The lockout"). Each lockout ends by itself, and a successful sign-in forgets the failures. The person sees only "Invalid username or password.", even with the right one. Unlock by hand only when someone can't wait. An unlock clears the failures, so if someone keeps failing on purpose, the account locks again.

- **In the console** (above): the namuroh realm, Users, the user, then switch off the lockout toggle at the top of their details ("Temporarily locked"). It shows only while they're locked.
- **With `kcadm.sh`,** on the VM, with `kc` as in "Rotating Keycloak's signing key" below:
  ```sh
  kc config credentials --server http://localhost:8080 --realm master --user bootstrap-admin   # asks for its password
  id=$(kc get users -r namuroh -q exact=true -q username=NAME --fields id --format csv --noquotes)
  kc get attack-detection/brute-force/users/$id -r namuroh     # "disabled": true while locked
  kc delete attack-detection/brute-force/users/$id -r namuroh  # unlocks
  ```

Restarting Keycloak doesn't unlock anyone: Keycloak 26.8 keeps the failures in its database (`test.sh` checks this).

## Rotating Keycloak's signing key

The namuroh realm signs access and ID tokens with one RSA key (RS256), from the key provider `rsa-generated` that Keycloak made with the realm. Services check those tokens against the keys Keycloak publishes at `/realms/namuroh/protocol/openid-connect/certs` (ADR 0007). Keycloak publishes a **passive** key there too (active off, enabled on): it signs nothing, but its tokens still verify. So a rotation has no gap: publish the new key first, sign with it next, and stop publishing the old one only after its tokens have expired (#40, measured below).

**When:** if the private key may have leaked (it's in Keycloak's schema, so a leaked database or backup counts: see "If the key leaked"), and otherwise at will. No schedule is set.

**What has to wait for what:**

| Lifetime | Value | Set by |
|---|---|---|
| Access and ID tokens | 5 minutes | the realm's `accessTokenLifespan`, and the gateway client's `access.token.lifespan` (`KC_GATEWAY_TOKEN_LIFESPAN`, `release/compose.yaml`) |
| Per-service tokens the gateway caches | up to 4.5 minutes | the gateway: until 30 s before they expire |
| Services' copy of the published keys | up to 15 minutes | ADR 0007, item 9: the refresh timer. An unknown key ID refreshes sooner |
| Gateway and Keycloak sessions, refresh tokens | 30 minutes idle, 10 hours at most | the gateway's Redis TTL; Keycloak's defaults, which the realm file doesn't set |

Refresh tokens are signed with the realm's HMAC key (`hmac-generated-hs512`), not the RSA key, so a rotation ends no session. Only tokens signed with the old RSA key need it published: 5 minutes is the floor, and the steps below keep it for a day.

**The steps,** over WireGuard (`infra/README.md`, "Admin access"), with `kcadm.sh` inside the running Keycloak. The console (above) shows the same under Realm settings, Keys, but commands leave a record. On the VM:

```sh
ssh namuroh
kc() { sudo docker exec -it namuroh-keycloak-1 /opt/keycloak/bin/kcadm.sh "$@" --config /tmp/kcadm.config; }
kc config credentials --server http://localhost:8080 --realm master --user bootstrap-admin   # asks for its password
# The RSA providers, and the keys with their status:
kc get components -r namuroh -q type=org.keycloak.keys.KeyProvider --fields 'id,name,providerId,config(priority,active,enabled)'
kc get keys -r namuroh --fields 'active(RS256),keys(kid,providerId,status,algorithm)'
```

Name each new key by its month, and give it that month as its priority, so the newest always outranks the others: `rsa-2027-01`, priority `202701`. `rsa-generated` has priority 100. Below, `NEW` and `OLD` are the providers' `id`s.

1. **Publish the new key, passive.** The realm's `id`, then the provider:
   ```sh
   kc get realms/namuroh --fields id
   kc create components -r namuroh -s name=rsa-2027-01 -s providerId=rsa-generated \
     -s providerType=org.keycloak.keys.KeyProvider -s parentId=<realm id> \
     -s 'config.priority=["202701"]' -s 'config.algorithm=["RS256"]' -s 'config.keySize=["2048"]' \
     -s 'config.active=["false"]' -s 'config.enabled=["true"]'
   ```
   Check: `kc get keys` shows it `PASSIVE`, the old one still `ACTIVE`, and the public list has both RS256 key IDs:
   ```sh
   curl -s https://auth.namuroh.com/realms/namuroh/protocol/openid-connect/certs | grep -o '"kid":"[^"]*","kty":"RSA","alg":"RS256"'
   ```
2. **Wait 15 minutes,** so every service's timer has fetched the new key (ADR 0007).
3. **Sign with the new key, and make the old one passive:**
   ```sh
   kc update components/NEW -r namuroh -s 'config.active=["true"]'
   kc update components/OLD -r namuroh -s 'config.active=["false"]'
   ```
   Check: `kc get keys` names the new key ID under `active.RS256`, both are still in the public list, and https://namuroh.com/me still shows the user after a fresh sign-in, in a private window. The gateway logs one "ID token signature; fetching the issuer's keys again" at that sign-in: it keeps the keys from discovery, and fetches them again only for a key ID it doesn't know (ADR 0006). Services refuse no token for its key (whoami's reason would be "token is unverifiable"):
   ```sh
   sudo docker logs --since 30m namuroh-gateway-1 2>&1 | grep "fetching the issuer's keys"
   sudo docker logs --since 30m namuroh-whoami-1 2>&1 | grep unverifiable
   ```
4. **A day later, disable the old key:** `kc update components/OLD -r namuroh -s 'config.enabled=["false"]'`. Keycloak stops publishing it and refuses its tokens at once; services refuse them after their next refresh, within 15 minutes. By then none are left unexpired. Check: one RS256 key ID in the public list, and sign-in still works.
5. **A week later, delete it:** `kc delete components/OLD -r namuroh`. That removes its private key from the database. Then `sudo docker exec namuroh-keycloak-1 rm /tmp/kcadm.config` and log out.

kcadm's sign-in lapses with the master realm's session, after 30 minutes idle: across the waits, sign in again (the `config credentials` line).

**keycloak-config leaves the keys alone.** The realm files name no `components`, so a deploy neither changes nor deletes a key added here, and `realm_drift.py` compares the two realm files only, never the running realm. Measured: a full keycloak-config run, with a passive key and a deleted one, kept every key as it was. Every deploy's run is a full one, its cache off (#171), and Keycloak's test (`services/keycloak/test.sh`) checks that a key provider added by hand survives one. Don't add the keys to the realm files: a provider in the file would put its private key in the repository.

**Rolling back:**
- After step 1: `kc delete components/NEW -r namuroh`. Nothing was signed with it.
- After step 3: swap the two `active` values back. Both keys are still published, so tokens signed with either still verify.
- After step 4: `kc update components/OLD -r namuroh -s 'config.enabled=["true"]'`. It's published again; services that refreshed in between fetch it on its first unknown key ID.
- After step 5: there's no going back to the deleted key. Rotate forward instead.

**If the key leaked,** speed matters more than a smooth switch: do step 1 with `active` on, skip step 2, and do steps 4 and 5 at once. Keycloak refuses the old key's tokens at once, and services within 15 minutes; restart them to drop the old key now: `sudo docker restart namuroh-whoami-1 namuroh-gateway-1` (the gateway's sessions are in Redis, so they survive). The gateway also keeps the keys it has until a key ID it doesn't know makes it fetch them again, so without the restart it would still trust the old key for logout tokens. For up to 5 minutes, sessions signed in before then get errors, until their tokens refresh: whoami's 401 for a per-service token the gateway cached, and the gateway's 503 ("sign-in is unavailable") where it must exchange a token Keycloak now refuses. Sessions themselves survive: their refresh tokens don't use the RSA key. If the whole database or a backup leaked, the HMAC key that signs refresh tokens leaked too: rotate `hmac-generated-hs512` the same way. That ends every session, and everyone signs in again (not tried).

**Measured** (#40, 2026-12-16, the local stack, Keycloak 26.8.2):
- **Passive keys are published.** A new provider with `active` off: the admin API listed it `PASSIVE`, the old one still `ACTIVE`, and the public key list held both RS256 key IDs; new tokens were still signed with the old key.
- **The switch.** With the new key active and the old one passive, new tokens carried the new key ID, and both lists still held both keys. A token signed before the switch, and one signed after, both passed at whoami (the new one fetched at once, on its unknown key ID). Through the gateway, a session from before the switch still answered, forwarding its cached token under the old key; a new sign-in worked, with one "fetching the issuer's keys again" in the gateway's log.
- **keycloak-config** ran three times during the rotations, and kept every key as it was: none deleted, none changed. An unchanged realm file makes it skip the import (its cache, on by default), so the last run turned the cache off (`IMPORT_CACHE_ENABLED=false`) to apply the whole file; it did, resetting the realm's token lifetime the spike had raised, and left the keys alone.
- **Disabling the old key.** It left the public list at once, and Keycloak's userinfo refused its token with 401. whoami still accepted that token from its copy for 13 minutes, until its 15-minute timer refreshed, then refused it with 401 ("token is unverifiable: ... key not found"); so did the gateway, which forwarded its cached token. A gateway session from before the rotation then refreshed with its old refresh token, and answered again under the new key.
- **The kcadm steps above,** as written, for a second rotation: `update -s` changed only the named setting, and the key itself, its key ID, stayed. Each rollback worked: swapping `active` back signed with the previous key again while tokens under either passed at whoami; re-enabling a disabled key put it back in the public list. Deleting the original provider removed it; a new sign-in through the gateway then worked.

The spike's tokens lasted an hour (the realm's and the gateway client's lifetimes raised for it), so they could outlive whoami's 15-minute timer.

## The egress rules

What the containers on Docker's networks may reach outside the VM (ADR 0021, "Egress"). `infra/host/metadata-block.sh` writes the rules, beside the metadata endpoint's (ADR 0013), in `DOCKER-USER`:

| From | To |
|---|---|
| Any container | The database's port, 1521 |
| The front door (`front`) and the egress proxies (`exit`), both in `10.90.0.0/24` | Port 443 |
| Docker's default bridge, where the deployer's tools ask the registry | Port 443 |

The rest is refused at once. Which host a service gets to is its proxy's to say: `services/egress`.

**The order matters.** The rules know the ways out that the release brings, so the release goes first. Each step is safe to stop after:
- **The release without the rules** works as before, and each deploy says that the VM's egress rules aren't in.
- **The rules without the release** would leave the front door and quake watch with no way out, so the script refuses to put them in, and the deployer refuses a release without the ways out once they are.

### Putting them in

On the Mac, over WireGuard; from step 4 on, in a clean checkout of `main` at the release's commit. Stop at the first line that isn't as it says here.

1. **Read the database's port,** and nothing else of its address. It must print `1521`, once:
   ```sh
   ssh namuroh "sudo sed -n 's/^DB_DSN=//p' /etc/namuroh/settings.env | grep -oiE '[(] *port *= *[0-9]+ *[)]' | tr -dc '0-9\n' | sort -u"
   ```
   Another port, or none, or two: stop. The rules need a change first.
2. **Merge, and let the timer deploy the release.** It starts the two egress proxies and replaces quake watch, the lottery calculator and the front door, so the site is away for the few seconds that the front door takes to start. Sign-ins are kept. Then make the new package `namuroh-egress` private (`tools/release/README.md`, "Adding an image").
   ```sh
   ssh namuroh 'sudo journalctl -u namuroh-deployer -n 60 --no-pager | grep -E "egress|running"'   # running ...:sha-<commit>
   ssh namuroh 'sudo docker ps --format "{{.Names}} {{.Status}}" | grep egress'                    # two lines, both (healthy)
   curl -s -o /dev/null -w '%{http_code}\n' https://namuroh.com/                                    # 200
   ```
3. **Wait for quake watch's next fetch,** at most 15 minutes after its last, which goes through its proxy. The first number is the hours since a good one, so it must fall to near 0; the second must be 0.
   ```sh
   ssh namuroh 'sudo docker exec namuroh-quakes-1 /quakes feed-status; sudo docker logs --since 20m namuroh-quakes-1 2>&1 | grep -E "fetch|feed"'
   ```
4. **Put the rules in.** They're applied with a reload, in one step, and nothing restarts:
   ```sh
   ssh namuroh 'sudo bash -s' < infra/host/metadata-block.sh
   ```
   First it reads the port again and looks for the front door on `front`, and changes nothing if either isn't right. After, it checks the chain, rule by rule, and tries from a container on each network: `namuroh_front` and `namuroh_exit` say `a way out`, every other network `no way out`, and `namuroh_default: reaches the database`. An internal network resolves no outside name, so `nc: bad address 'ghcr.io'` shows before its line: that's the check working. If a check fails it says which and exits 1, with the rules in: [take them out](#taking-them-out).

### The checks after

1. **The site, and its data from the database:** 200, then three quakes.
   ```sh
   curl -s -o /dev/null -w '%{http_code}\n' https://namuroh.com/
   curl -s 'https://namuroh.com/api/quakes/recent?limit=3'
   ```
   Then sign in, in a private window: Keycloak asks the database too.
2. **The deployer:** deploy the running release again. It runs the migrations, which have nothing to do, and the realm's step, and restarts no service. It must say `port 443: in reach from the release's ways out alone (namuroh_exit namuroh_front)`, then `running ...`.
   ```sh
   ssh namuroh 'sudo /opt/namuroh/deploy/deployer/deployer.sh deploy ghcr.io/mk-imagine/namuroh-release:main'
   ```
3. **The front door's way to its certificates:** it must print `200`.
   ```sh
   ssh namuroh 'sudo docker exec namuroh-proxy-1 wget -q -S -O /dev/null https://acme-v02.api.letsencrypt.org/directory 2>&1 | grep -o "HTTP/1.1 200"'
   ```
   The next renewal is the full check, and the certificate's alarm watches for one that doesn't come.
4. **Quake watch's next fetch,** as in step 3 above, and once more the next day.

### Taking them out

It's a reload too, and restarts nothing. The metadata endpoint's rules stay.
```sh
ssh namuroh 'sudo bash -s -- --metadata-only' < infra/host/metadata-block.sh
```
Each deploy then says that the egress rules aren't in. **Do this before rolling back** to a release from before the egress proxies: the deployer refuses it otherwise. To put the rules back, once a release with the proxies runs again, start at step 4 above.

## Production's compose file

`release/compose.yaml` is the local stack's platform, in production's form:
- **No local-only pieces:** no database container (production's is Autonomous Database), and no local CA (Caddy gets Let's Encrypt certificates).
- **Images only by the record's digests:** nothing is built.
- **Built into images, not mounted:** the migrations, in the migration runner's image, and production's realm, in keycloak-config's (`services/keycloak/realm/production/`).
- **Restarts:** each long-running service restarts after a reboot on its own (`restart: unless-stopped`).
- **Locked down** (#251): every service has a read-only root filesystem, drops every Linux capability (`cap_drop: [ALL]`) and gains no privileges on exec (`no-new-privileges:true`), through the file's `x-locked` settings. What a service writes goes to its named volume, or to a tmpfs, emptied at each start: Keycloak's and its owner run's `/tmp` and `/opt/keycloak/data`, keycloak-config's and Redis's `/tmp`, the app server's `/data` and the front door's `/config`. The others write nothing outside their volumes. The local stack's file sets the same for each service the two share, so its tests run production's settings, and `hardening.py` (CI) fails a service in either file without them unless its short exception list names the service with the reason: today only the local database, Oracle Free.
- **Its own runtime secret** (ADR 0002, ADR 0013): a service X that uses the database takes `db-svc-X-runtime`, and `hardening.py` (CI) fails one that takes any other secret, unless its short `SECRETS` list names it with the reason: the migrations, Keycloak's owner run and its realm step, and the passwords Redis and the gateway use between them and with Keycloak. A schema owner's secret is for a one-off job alone, listed or not. A new service that signs in as its own runtime user needs no entry.
- **Volumes:** `redis-data` (sessions), `proxy-data` (certificates), and `published`, the renderer's files for published pages and recent releases' assets (ADR 0019). `published` is a cache of the pages schema, which the nightly backup holds; it isn't backed up and the drill ignores it. After a VM rebuild or a restore it starts empty, and the renderer's start writes every published page again.
- **Networks:** step 5's checks run on each.
  - `default`, which every service but the renderer and the egress proxies is on.
  - `render`, internal, with the pages service and the renderer alone: nothing else reaches the renderer, and the renderer reaches nothing else.
  - `quakes-out` and `lottery-out`, internal, each with one service that fetches outside data and its egress proxy (`services/egress`).
  - The two ways out (ADR 0021, "Egress"): `front`, the front door's, for its certificates, and `exit`, the egress proxies'. Their addresses are set in the file, since [the egress rules](#the-egress-rules) know them by those. The front door is on `default` too, and `gw_priority` makes `front` the one it leaves by.

**Its settings file** (`SETTINGS_FILE`) gives four values:

```sh
SITE_HOST=namuroh.com
AUTH_HOST=auth.namuroh.com
DB_DSN=(description=...)   # the Autonomous Database's TLS descriptor
BACKUP_BUCKET_URI=https://objectstorage...oraclecloud.com/n/.../b/.../o/   # the stack's output backup_bucket_uri (ADR 0009)
```

**Its secrets,** by Vault's names (`infra/vault.tf`, `vm_secret_names`), each read by the deployer at deploy time. Values go in through the console, where Vault can generate those that only machines use (ADR 0013).

**How a database password is generated** (#220). A new service's `db-svc-…-owner` and `db-svc-…-runtime`, like the pages service's, are made with Vault's automatic generation, so no one sees them:
- generation type `PASSPHRASE`;
- template `DBAAS_DEFAULT_PASSWORD`;
- length 30.

Its values are letters, digits, `#`, `-` and `_`, which every use of a database password takes as it is (see what a password the migrations take may hold, below). whoami's and Keycloak's four secrets (2026-12-14) came before this: they are 30 letters and digits, made outside Vault. They stay as they are; re-creating them isn't needed.

| Secret | Who gets it |
|---|---|
| `db-admin` | The migrations, as ADMIN. It already exists: the database was created with it |
| `db-svc-whoami-owner`, `db-svc-keycloak-owner`, `db-svc-pages-owner`, `db-svc-quakes-owner`, `db-svc-lottery-owner` | The migrations, which create each schema's owner with it; and Keycloak's owner run |
| `db-svc-whoami-runtime`, `db-svc-keycloak-runtime`, `db-svc-pages-runtime`, `db-svc-quakes-runtime`, `db-svc-lottery-runtime` | The migrations, which create each runtime user with it; whoami, Keycloak, the pages service, quake watch and the lottery calculator |
| `keycloak-bootstrap-admin` | Keycloak's owner run, which creates that admin the first time; keycloak-config, which signs in with it |
| `keycloak-client-gateway` | keycloak-config, which sets the gateway client's secret; the gateway |
| `redis-gateway` | Redis and the gateway |
| `db-backup-dump` | The migrations, with its version number (`db-backup-dump.version`): the runner stores each new version for the nightly backup to encrypt each dump with (ADR 0009). Keep a copy of each version in the password manager: a restore needs it, for as long as its dumps are kept, a year. See [Rotating the dump password](#rotating-the-dump-password) |
| `db-keepalive` | The migrations, which create the keep-alive's user with it; the daily keep-alive, which signs in with it (ADR 0001) |
| `deployer-registry-token` | The deployer alone: a classic GitHub token with `read:packages` only (ADR 0011). No container gets it |

**What a password the migrations take may hold** (#242): printable ASCII but `"` and `'`, at most 1024 bytes. That's every `db-svc-…`, `db-keepalive` and `db-backup-dump`. The migration runner puts each into SQL as it is, inside `identified by "…"` or, for the dump password, a `'…'` string, so it refuses any other before running any SQL, naming the secret's file and never its value (`tools/migrate/README.md`). Autonomous Database has its own rules for a database password besides: 12 to 30 characters, with an uppercase letter, a lowercase letter and a digit, and not the user's name (Oracle's "About User Passwords on Autonomous AI Database"). Vault's generated values (#220), 30 letters, digits, `#`, `-` and `_`, pass the runner's check as they are. The dump password's own rule is stricter: see [Rotating the dump password](#rotating-the-dump-password).
