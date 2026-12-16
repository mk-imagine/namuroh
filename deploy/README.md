# deploy

What production runs from: the deployer, production's compose file, and the public key that verifies each release's signature (ADR 0011). Layout: ADR 0012.

| Path | What |
|---|---|
| `cosign.pub` | The release key's public half. The VM gets the same file |
| `deployer/deployer.sh` | The deployer: deploys the newest signed release record, whole and in order |
| `deployer/plan.py` | Its reading of a record: the images it lists, and the allowlist for its compose file |
| `deployer/namuroh-deployer.service`, `.timer` | systemd: a run every five minutes, and one after boot |
| `deployer/test.sh` | The deployer against real signed records in a throwaway registry |
| `deployer/backup-age.sh`, `namuroh-backup-check.service`, `.timer` | The backups' outside check (ADR 0009, #50): hourly, the newest dump's age, posted as `backup_age_hours` for the alarm "no recent backup". It also posts the restore drill's and the keep-alive's ages, Keycloak's index check and Keycloak's memory (below). Its test: `backup-age-test.sh` |
| `deployer/drill.sh`, `drill.py`, `namuroh-drill.service`, `.timer` | The restore drill (ADR 0009, #51): monthly, a fresh Always Free database in `namuroh-drill`, the newest nightly backup restored and checked, then deleted. Its offline tests: `test_drill.py`, and `drill-test.sh` for the cleanup; the rest, below |
| `deployer/keepalive.sh`, `keepalive.py`, `namuroh-keepalive.service`, `.timer` | The database's keep-alive (ADR 0001, #90): daily, signs in as `keepalive` and runs one query, so Always Free never stops the database. Its tests: `test_keepalive.py`, and `keepalive-test.sh` with stand-ins |
| `deployer/check-release.sh` | Production's compose file passes the allowlist, and every secret it names is one Vault's policy allows |
| `release/compose.yaml` | Production's compose file, carried in each release record (#92) |

## The deployer

A script of our own, run by a systemd timer, as root (ADR 0011, ADR 0013). Nothing runs between deploys. Each run reads `namuroh-release:main`; if that record isn't running yet, it deploys it:

1. **Verifies** the record's signature, then every image it lists: signed by `cosign.pub`, from `main`.
2. **Renders** the record's compose file in a sandbox: a container with no network that sees only the record, so `env_file`, `include` and `extends` read nothing from the VM, and interpolation sees only the images, `SECRETS_DIR` and the settings file. Every later step uses that rendered file, never the record's own.
3. **Checks it against the allowlist** (`plan.py check`): ordinary container settings only. Refused, among others: privileged mode, added capabilities, devices, host folders, the host's network or process namespaces, an image the record doesn't list, a secret outside `SECRETS_DIR` or named `deployer-…`, and any setting not on its lists.
4. **Writes each secret a service names,** read from Vault, to `SECRETS_DIR`: a root-only folder (0700) in memory, each file readable (0444) so a container's own user can read what's mounted into it, at `/run/secrets/<name>` (ADR 0013).
5. **Refuses to go on if any container can reach the metadata endpoint,** a bare TCP connect from a container on each of the project's networks (ADR 0013's firewall rule). A probe that can't run refuses too: it proves nothing either way.
6. **Holds Keycloak back** if the record's Keycloak version differs from the one its schema records (`migrate keycloak-version`): Keycloak and `keycloak-config` stay as they run, until #94's schema backup exists (ADR 0011). A rebuild at the same version deploys.
7. **Deploys in order:** the migrations; Keycloak's owner run and Keycloak, when Keycloak changed; its realm (`keycloak-config`); any other `deploy` step; then each other service, in dependency order, one at a time, each stopped before its new version starts (ADR 0010); then removes services the record dropped.

A failure stops the run where it is, and the next run tries again. **Every run ends with a heartbeat** (ADR 0015): the metric `deploy_ok` in the namespace `namuroh`, 1 when the run ended well (deployed, repaired or up to date), 0 when it failed. Two alarms email the alert topic (`infra/alerts.tf`): **deploys are failing** (no run ended well for 15 minutes), and **the deployer stopped reporting** (no heartbeat for an hour: the VM, Docker or the timer is down). The same post carries `keycloak_up`, whether Keycloak is up (see [Keycloak down](#keycloak-down)). Migrations aren't undone (ADR 0003).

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
| `RUN_DIR` | Where each run's scratch space goes, `/run` by default: the registry sign-in stays in memory |

The images it uses itself are pinned by digest in `deployer.sh`: Docker's CLI with Compose (the sandbox), busybox (the metadata check), and Oracle's CLI (Vault, on the host's network, which the firewall rule leaves alone). Dependabot doesn't read those pins, so they're updated by hand.

### Tests

```sh
python3 -m unittest discover -s deploy/deployer -p 'test_*.py'   # the allowlist, the record's images, the drill's comparisons, the keep-alive's retries
deploy/deployer/test.sh                                          # 77 checks
```

`test.sh` runs the real `deployer.sh` against real release records (`tools/release/record.sh`), signed with throwaway keys, in a throwaway registry, with stand-in images that log each step they're asked to do. It checks:
- **A first deploy:** it runs in order, the secret arrives as a file, and the next run finds nothing to do.
- **A changed service:** only that service restarts.
- **Rollback:** over a newer schema it stops, naming the migrations the older release lacks, unless told to accept them. It skips the migrations, which the older runner would refuse, and the timer holds after it. The same release deployed as an ordinary deploy is refused at the migrations, and a newer release ends the hold.
- **A probe that can't run:** refused, like a reachable endpoint.
- **A reboot:** every container stopped and every secret file gone. The next run repairs the running release, without its migrations.
- **Keycloak:** an upgrade is held back, and a same-version rebuild is deployed.
- **Refusals,** each leaving everything as it was: a record signed with another key, privileged mode, and a reachable metadata endpoint.
- **`keycloak_up`** (#175): 1 while Keycloak runs and passes its healthcheck; 0 when its healthcheck fails (its stand-in's readiness file removed), and when it's stopped and the run fails before it could start it; nothing from a pass that finds the lock taken while Keycloak is stopped, as during an owner run. The next run starts a stopped Keycloak again, and posts 1.

`check-release.sh` renders `release/compose.yaml` in the deployer's sandbox, with made-up digests and settings, and runs the allowlist on it. It also checks that every secret it names is in `infra/vault.tf`'s `vm_secret_names`, which the VM's policy allows. It prints the plan.

CI's `deployer` job runs all three, the backup check's, the drill's and the keep-alive's offline tests, and shellchecks those scripts, on PRs that touch `deploy/`, `tools/release/`, `infra/vault.tf` or `infra/database.tf`.

## The restore drill

On the 2nd of each month at 5:00 am Pacific, `namuroh-drill.timer` runs `drill.sh` as root on the VM (ADR 0009, #51). It:
1. deletes any database an earlier run left in `namuroh-drill`;
2. creates one there: Always Free, production's version, TLS, admitting only the VM, with a random ADMIN password that's never stored;
3. restores the newest nightly backup into it as a real restore would (ADR 0009, #52): the release's runner applies the admin folder alone, with the backup job off, then the import. It compares the copy with the fingerprint the backup took, signs in as whoami's runtime user and writes a row, and last checks that a full migration run finds nothing to apply (`drill.py restore`, in the release's `migrate` image);
4. runs the release's Keycloak on the copy, validate only, and signs the realm's `drill` user in through it. Production's realm keeps `drill` disabled and without a password. Only the copy enables it, with a password made for the run and a temporary password-login client. The token's `namuroh_uid` must be `drill`'s ID, and the copy's signing keys production's (`drill.py keycloak`);
5. deletes the database, pass or fail, and posts `drill_ok` (1 or 0). A database still in `namuroh-drill` after that fails the run, since it takes the one slot the next drill needs; so does one an earlier run left that won't delete.

On a pass it records the time in `/data/namuroh-deployer/drill-passed`, on the data volume, so a rebuilt VM keeps it (#165). The hourly backup check posts its age as `drill_age_days`, or the age since the first install (`drill-installed`, beside it) before the first pass. That folder missing means the data volume isn't mounted: the drill then fails at its start, and the check posts 9999 rather than an age counted from anything else. Alarms: "the restore drill failed", and "no passing restore drill in 35 days" (`infra/drill.tf`).

To run one now, and follow it:
```sh
ssh namuroh 'sudo systemctl start --no-block namuroh-drill && sudo journalctl -u namuroh-drill -f'
```
A drill takes the second Always Free slot for its run, about 10 to 20 minutes. A real restore into a fresh database deletes any database in `namuroh-drill` first (ADR 0009).

## Rotating the dump password

Every dump is encrypted with the dump password (ADR 0009, #57), and only the password it was made with opens it. So a rotation keeps each old password for as long as its dumps are kept.

**Where the password lives:**
- **Vault's `db-backup-dump`,** each version a password. The deployer and the drill read its current version.
- **The table `db_backup.backup_secret`,** one row a password. The nightly job encrypts with the newest row (`migrations/_admin/025`), never with Vault.
- **The password manager,** one entry a version, for restores.

**A new Vault version alone changes nothing for the job.** `migrations/_admin/019` stored the first password, once: the runner never applies a file twice, and an applied file never changes (ADR 0003). The checksum covers the file's text before its `{{BACKUP_DUMP_PASSWORD}}` is filled, so a new value doesn't trip it either. Each rotation therefore adds an admin migration that stores Vault's current version again, as a new row. On a fresh database (a restore, the drill, CI, the local stack), 019 and every such file run at once and all store the same, current value. The job needs nothing more.

**A dump doesn't record which password made it.** The drill always opens the newest nightly dump with Vault's current version. So from the new Vault version until the first nightly after the deploy that stores it, the drill opens an old dump with the new password, and fails (`ORA-39176`, a wrong password). The steps below keep that window off the drill's run.

**Before a rotation:**
- **Not on the 1st, or on the 2nd before the drill** (5:00 am Pacific), and in one sitting: the Vault version, then the deploy that stores it.
- **The last drill passed** (no "restore drill" alarm, and `/data/namuroh-deployer/drill-passed` under 35 days old). That run opened a dump with the version about to become the previous one.

**To rotate:**
1. **Make the new password** on the Mac, letters and digits only, up to 128 characters (019 puts it inside a SQL string; the table's column holds 128):
   ```sh
   openssl rand -hex 32
   ```
2. **Keep it in the password manager first,** as a new entry beside the old: `db-backup-dump`, its Vault version number (one more than the current one), and the date.
3. **Add it to Vault as a new current version.** In the console: the vault `namuroh-secrets`, the secret `db-backup-dump`, **Create Secret Version**, plain text, the new password. The previous version stays, as "previous" and then "deprecated", readable by its number. Always Free allows 40 versions of each secret (ADR 0013).
4. **Store it for the job,** with the next admin migration, through a PR and a release as usual. Merge it only after step 3: the deploy fills `{{BACKUP_DUMP_PASSWORD}}` from Vault's current version, and a file applied before the new version exists stores the old one for good. For example, `migrations/_admin/029_insert_db_backup_secret_2.sql`:
   ```sql
   -- The dump password's second version (deploy/README.md, "Rotating the dump
   -- password"): Vault's current db-backup-dump, stored again. The job
   -- encrypts with the newest row. Letters and digits only.
   insert into db_backup.backup_secret (password) values ('{{BACKUP_DUMP_PASSWORD}}')
   ```
   The deployer applies it with the release's other migrations. The next nightly job, and every one after, encrypts with the new password.
5. **The morning after,** once that night's job has run, run the drill now, and follow it ([The restore drill](#the-restore-drill)):
   ```sh
   ssh namuroh 'sudo systemctl start --no-block namuroh-drill && sudo journalctl -u namuroh-drill -f'
   ```
   A pass shows that the new nightly dump opens with Vault's new current version, so the job stored it. An import that fails with `ORA-39176` means it didn't: the dump was made with the old password, so step 4 ran before step 3, or not at all. Then rotate again from step 3, with a new password and a new file.
6. **Record the first dump it made** in the new password manager entry. The drill's log names it: `restoring nightly/namuroh-<UTC time>.dmp`.

**No undo.** Promoting the previous version back in Vault doesn't change the table, so the job would go on with the new password and the drill would fail. To go back to an old password, rotate again with it.

**How long to keep an old version.** Until its last dump has left the bucket. Its last dump is the night before the first new one: under `nightly/` for 30 days and, if it was that month's first, under `monthly/` for 365 (`infra/storage.tf`). So keep the old version in Vault and its password manager entry at least 366 days past the first new dump. Before deleting either, check in the console (bucket `namuroh-backups`, `monthly/`) that the oldest dump there is no older than that first new one. Nothing needs it sooner, and a version never deleted costs nothing while there are fewer than 40. The old rows in `db_backup.backup_secret` stay: the job reads only the newest, and a restore into a fresh database brings back only the current one.

**Restoring an older dump.** A dump's name is its time, in UTC. It was made with the newest version whose first dump (step 6) is at or before it. Take that version's password from the password manager, or Vault's by its number. A wrong one fails at once with `ORA-39176` and changes nothing, so a dump made the night of a rotation can be tried with the version on either side. The drill can't open an older dump: it takes the newest, with the current version.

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

It verifies the earlier record and its images like any deploy. Then it asks the earlier release's migration runner which migrations the database has that it doesn't (`migrate ahead`). If there are any, it names them and stops: the older code would run against those changes. If it can, run it again with `--accept-newer-schema`. Then it deploys the earlier release in order, apart from the migrations. It prints `running <record> (commit <sha>)` when it's done. A failure stops it partway, as any deploy does; then run it again, or deploy a named record (below).

**What a rollback doesn't undo:**
- **Data.** Restoring a schema from its backup, the data with it, is a separate step for when the data itself must go back, losing every write since. It comes with the backups (#94).
- **The migrations.** They're forward-only (ADR 0003), so a rollback doesn't run them. The older runner would refuse anyway: the schema holds migrations its files don't have. The older release runs on the newer schema, so a rollback works only when it can.
  - An additive migration, such as a new table or a new column with a default, is fine.
  - A dropped or renamed column isn't: roll forward with a fix instead.
- **Keycloak's schema.** Keycloak can't run an older version against a newer schema, so if the release rolled back from upgraded Keycloak, the deployer keeps the newer Keycloak and keycloak-config, and says so.
- **Secrets.** They're read from Vault's current versions at every deploy. A rotation is undone in Vault (ADR 0013), not by a rollback. The dump password's can't be (see [Rotating the dump password](#rotating-the-dump-password)).

The realm does go back: keycloak-config applies the older release's realm file.

**Afterward,** the timer holds on the rolled-back release while `main` is still the release rolled back from, so the next run doesn't undo the rollback. Merging a fix publishes a newer record, which the timer deploys as usual, ending the hold.

**Going forward again by hand,** to the release rolled back from, or to any earlier one, by its record:

```sh
sudo /opt/namuroh/deploy/deployer/deployer.sh deploy ghcr.io/mk-imagine/namuroh-release:main
sudo /opt/namuroh/deploy/deployer/deployer.sh deploy ghcr.io/mk-imagine/namuroh-release:sha-<commit>
```

Each Release run's summary names its record, and each record is tagged `sha-<commit>`. An ordinary deploy runs the migrations, so it can't go back past a migration; that's what `rollback` is for.

**Running `rollback` twice** goes back to where it started: the record before is then the one rolled back from.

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

Not covered: the sign-in path through Caddy (the realm's discovery document at `https://AUTH_HOST`), and the other services' health. A stopped gateway, whoami, proxy or Redis is started again by the same repair, and a repair that fails raises **deploys are failing**; one that runs but fails its healthcheck raises nothing yet.

To see it now, over WireGuard:
```sh
ssh namuroh 'sudo docker ps -a --filter name=keycloak; sudo journalctl -u namuroh-deployer -n 20 | grep -i keycloak'
```

## Keycloak's admin console

The web reaches only the namuroh realm: Caddy answers 404 for Keycloak's admin console, its admin API and the master realm (#141). Keycloak publishes its port on the VM's loopback alone, `127.0.0.1:8081`, and its console's address (`KC_HOSTNAME_ADMIN`) and the master realm's `frontendUrl` (`services/keycloak/realm/production/master.json`) are both `http://localhost:8081`, so the console and its sign-in stay on that address.

**To open it,** with the WireGuard tunnel up (`infra/README.md`, "Admin access"):

```sh
ssh -N -L 8081:127.0.0.1:8081 namuroh
```

then open http://localhost:8081/admin/ and sign in. Port 8081 must be free on the Mac. The master realm locks an account for a while after repeated failed sign-ins (`bruteForceProtected`).

**To close it,** press Ctrl-C in that terminal: it ends at once, open browser connections included. `-N` opens no shell, only the tunnel. Without it, `exit` closes the shell, but ssh then waits for every forwarded connection to close ("Waiting for forwarded connections to terminate..."), and the console's tab keeps some open, so it can hang for minutes. Close the tab first, or press Enter, then `~.` to disconnect at once.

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
   Check: `kc get keys` names the new key ID under `active.RS256`, both are still in the public list, and https://namuroh.com/whoami/me still answers after a fresh sign-in, in a private window. The gateway logs one "ID token signature; fetching the issuer's keys again" at that sign-in: it keeps the keys from discovery, and fetches them again only for a key ID it doesn't know (ADR 0006). Services refuse no token for its key (whoami's reason would be "token is unverifiable"):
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

## Production's compose file

`release/compose.yaml` is the local stack's platform, in production's form:
- **No local-only pieces:** no database container (production's is Autonomous Database), and no local CA (Caddy gets Let's Encrypt certificates).
- **Images only by the record's digests:** nothing is built.
- **Built into images, not mounted:** the migrations, in the migration runner's image, and production's realm, in keycloak-config's (`services/keycloak/realm/production/`).
- **Restarts:** each long-running service restarts after a reboot on its own (`restart: unless-stopped`).

**Its settings file** (`SETTINGS_FILE`) gives four values:

```sh
SITE_HOST=namuroh.com
AUTH_HOST=auth.namuroh.com
DB_DSN=(description=...)   # the Autonomous Database's TLS descriptor
BACKUP_BUCKET_URI=https://objectstorage...oraclecloud.com/n/.../b/.../o/   # the stack's output backup_bucket_uri (ADR 0009)
```

**Its secrets,** by Vault's names (`infra/vault.tf`, `vm_secret_names`), each read by the deployer at deploy time. Values go in through the console, where Vault can generate those that only machines use (ADR 0013).

| Secret | Who gets it |
|---|---|
| `db-admin` | The migrations, as ADMIN. It already exists: the database was created with it |
| `db-svc-whoami-owner`, `db-svc-keycloak-owner` | The migrations, which create each schema's owner with it; and Keycloak's owner run |
| `db-svc-whoami-runtime`, `db-svc-keycloak-runtime` | The migrations, which create each runtime user with it; whoami and Keycloak |
| `keycloak-bootstrap-admin` | Keycloak's owner run, which creates that admin the first time; keycloak-config, which signs in with it |
| `keycloak-client-gateway` | keycloak-config, which sets the gateway client's secret; the gateway |
| `redis-gateway` | Redis and the gateway |
| `db-backup-dump` | The migrations, which store it for the nightly backup to encrypt each dump with (ADR 0009). Keep a copy in the password manager: a restore needs it, for as long as its dumps are kept, a year. A new version alone doesn't reach the job: see [Rotating the dump password](#rotating-the-dump-password) |
| `db-keepalive` | The migrations, which create the keep-alive's user with it; the daily keep-alive, which signs in with it (ADR 0001) |
| `deployer-registry-token` | The deployer alone: a classic GitHub token with `read:packages` only (ADR 0011). No container gets it |
