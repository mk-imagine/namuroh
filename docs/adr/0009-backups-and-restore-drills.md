# ADR 0009: Backups and restore drills

**Status:** Accepted (2026-12-11). Proposed 2026-12-10. **Revised 2026-12-14** (proposed and accepted the same day): production's job, its hour, lock and retries, retention in two tiers, and the outside check (#94, #49, #50, #56, #59, #60). **Revised again 2026-12-14** (proposed and accepted the same day): as built, and the outside check hourly. **Revised again 2026-12-15** (proposed and accepted the same day): the restore drill, scripted, on the VM, monthly, against a fingerprint taken at backup (#51). **Revised again 2026-12-15** (proposed and accepted the same day): a restore creates the users' profiles first; the drill's quota and slot, tested. **Revised again 2026-12-15** (proposed): a restore into a fresh database runs the admin folder first, with the release's runner, then imports; the drill does the same and checks that a migration run then finds nothing to apply (#52). **Revised 2026-12-15** (proposed and accepted the same day): the keep-alive user comes from the admin folder, so a restore recreates nothing by hand (#90). **Revised 2026-12-16** (proposed and accepted the same day): rotating the dump password (#57). **Revised again 2026-12-16** (proposed and accepted the same day): the drill's times live on the data volume, so a rebuilt VM keeps the drill's age (#165). **Revised a third time 2026-12-16** (proposed and accepted the same day): the in-place restore tested on Always Free (#54). **Revised a fourth time 2026-12-16** (proposed and accepted the same day): the dump password follows Vault's version at every deploy, and each dump names its version (#169). **Revised 2026-12-17** (proposed and accepted the same day): a backup of Keycloak's schema before each Keycloak upgrade (#206). **Revised 2026-12-18 by ADR 0020:** the fingerprint holds object grants too (`migrations/_admin/038`), since the pages service's runtime user writes through one. **Revised 2026-12-19 by ADR 0022:** the drill also checks quake watch's runtime user and its object grants. **Revised again 2026-12-19** (proposed and accepted the same day): a failed drill keeps alerting until a drill passes (found with #233). **Revised 2026-12-22 by ADR 0025:** the drill also checks the lottery calculator's runtime user and its object grants. **Revised 2026-12-23** (proposed 2026-12-22, accepted 2026-12-23): whoami's and the pages service's runtime users have object grants alone, like quake watch's, so a restore in place brings their grants back from the dump; after one from an older dump, the migrations run (#224). **Revised 2026-12-31 by ADR 0025** (accepted 2027-01-01): the drill also writes, as the lottery's runtime user, the two tables its job writes, in a transaction it rolls back.
**Spike:** S5. Results in `spikes/s5/README.md`.

## Context

An Always Free database can't be restored from Oracle's own backups (plan, "Facts checked on 2026-12-07"), so all data needs backups we run ourselves. Every service schema and Keycloak's live in that one database (ADR 0004). Autonomous Database gives no access to its file system, so a backup has to run entirely from SQL.

S5 tested Data Pump run that way in two places:
- **Locally,** on Oracle Free 23.26.4 in Docker.
- **On Always Free,** on namuroh-dev in `qweezy` (26ai, 23.26.4.1). There it also restored a backup from Object Storage into a second Always Free database, and signed the test user in through Keycloak running on it.

The plan's pass criterion: the restore produces identical data and a working sign-in.

## Decision

**What is backed up.**
- One Data Pump export a night, in schema mode, of every service schema, Keycloak's schema, and their runtime users.
- All of them in one job, as of one moment (`FLASHBACK_TIME => SYSTIMESTAMP`), so Keycloak's users and every service's rows agree with each other.
- The dump carries each schema's user, password verifier, grants, quota and own migration history. It doesn't carry what the admin folder makes outside those schemas: the users' profiles, `db_backup` with its job, procedures and dump password, and ADMIN's record of the admin folder (ADR 0003).
  - A schema-mode export carries each user with its profile's name, but not the profile. Since ADR 0010's session limits, every service user has one, so on a fresh database each `CREATE USER` fails (`ORA-02380`), and everything after it fails too. S5 predates the profiles. Found by the drill's first run, on namuroh-dev, 2026-12-15.
  - **So a restore into a fresh database runs the admin folder first** (revision 2026-12-15, #52), with the release's own runner: `migrate apply --admin-only`, with the deployer's settings and secrets. That makes the profiles, the service users with their passwords from Vault (the same ones the dump carries), `db_backup` and everything it needs, and ADMIN's record, so a restored database is the same as one built by migrations. Then the import brings back the schemas, each with its own record, and the next deploy's run finds nothing to apply.
  - The import then reports `ORA-31684` (the user already exists) once for each service user, and on Autonomous Database `ORA-39111` once for each user's password history, skipped because the user exists (the drill's run on production, 2026-12-15; Oracle Free doesn't report it). Those are expected; any other error is a failure.
  - Rejected: bringing back only ADMIN's record, in the dump or beside it, would mark `db_backup` as made when it isn't, so backups would stop with nothing to say why until the stale-backup alarm. Making the admin folder's files safe to apply again would mean changing files already applied, which ADR 0003 forbids.
- One file restores everything, or any one schema, so there is no file per service.

**How it runs: a scheduled job in the database (`DBMS_SCHEDULER`), not cron on a VM.**
- The job:
  1. exports, encrypted and compressed, into `DATA_PUMP_DIR`;
  2. uploads the file and its log to Object Storage with `DBMS_CLOUD.PUT_OBJECT`, through the database's resource principal (`OCI$RESOURCE_PRINCIPAL`);
  3. deletes its local copies, which count against the database's 20 GB.
- It is owned by a backup user, `db_backup`, with these grants on Autonomous Database (S5's migrations 006–009):
  - `CREATE SESSION` and `CREATE JOB`;
  - `CREATE TABLE` with a quota, since Data Pump keeps each job's state in a table in its owner's schema (without it: `ORA-31626: job does not exist`);
  - `DATAPUMP_CLOUD_EXP`, since ADMIN can't grant `DATAPUMP_EXP_FULL_DATABASE` there;
  - `EXECUTE` on `DBMS_CLOUD`;
  - the resource principal (`DBMS_CLOUD_ADMIN.ENABLE_RESOURCE_PRINCIPAL`).
- The job is an anonymous PL/SQL block. An invoker-rights procedure also works. A definer-rights procedure doesn't: Oracle turns roles off inside it, and the export fails with `ORA-31631: privileges are required`.
- **Why in the database:**
  - no admin password sits in a job or on a VM;
  - no secret is stored for Object Storage;
  - the data never passes through a VM.
- **The cost:** a failed job is silent, and so is a late one: a job due while all 30 sessions are taken waits about 10 minutes, unrecorded, before it starts (ADR 0010). Something outside the database must check that the newest backup is recent.

**Every dump is encrypted and compressed** (`ENCRYPTION=ALL`, `ENCRYPTION_MODE=PASSWORD`, `COMPRESSION=ALL`), not only copies kept outside `namuroh`.
- A dump holds every password verifier, and Keycloak's client secrets and signing keys. Unencrypted, it undoes the database's encrypted storage: Data Pump warns `ORA-39173: Encrypted data has been stored unencrypted in dump file set`.
- Encryption cost no measurable time, and compression cut the file to a fifth.
- **The dump password is kept in two places:**
  - in a table owned by `db_backup`, for the job. ADMIN can read it too, but ADMIN can read the data directly anyway;
  - in the password manager, for restores, since a lost database takes the table with it.
- For production, the password never goes to namurim or into `qweezy` (ADR 0001's condition for a copy outside `namuroh`).

**Object Storage.** OCI Object Storage: one private bucket per environment, in the Standard tier, in the database's compartment and the tenancy's home region.
- **Standard, not Infrequent Access or Archive.** Infrequent Access charges to read files back, and an archived file takes hours to become readable. A restore should be quick.
- **The home region,** beside the database, since Always Free allowances are for the home region.
- **It fits the Always Free allowance with room to spare.** From Oracle's Always Free page, read 2026-12-10:

  | | Always Free allowance | Backups at today's size |
  |---|---|---|
  | Storage | A paid (pay-as-you-go) account: 10 GB in each of Standard, Infrequent Access and Archive. An Always Free-only account: 20 GB across the three | About 7 MB a night: about 210 MB for 30 nights |
  | Requests | 50,000 a month | About 2 uploads a night, plus a few listings: about 100 a month |
  | Outbound data | 10 TB a month | 7 MB a night, which stays in the region |

  The page doesn't say whether a paid account going over is billed or refused. The lifecycle rule keeps the bucket far below either way.
- The database reaches it through a dynamic group that matches its OCID alone.
- A policy grants that group `OBJECT_INSPECT`, `OBJECT_READ` and `OBJECT_CREATE`, on that bucket only:

  ```
  Allow dynamic-group '<domain>'/'<group>' to {OBJECT_INSPECT, OBJECT_READ, OBJECT_CREATE} in compartment <compartment> where target.bucket.name = '<bucket>'
  ```

- **The database can't delete its backups.** S5's delete was refused. So old backups are deleted by the bucket's lifecycle rules, not by the job.

**Restores.**
- **The target is an Autonomous Database.** A database can import a dump only if its time zone file is at least as new as the source's. Autonomous Database updates its own (version 47 in S5), and the newest Oracle Free image (23.26.4) ships 46. So Data Pump refuses an Always Free backup on Oracle Free (`ORA-39405`).
  - This drops the plan's "local database on the Mac" as a drill target for production.
- **Which restore depends on what broke:**

  | What broke | Restore into | The old database |
  |---|---|---|
  | **The data** (a bad migration, deleted rows), while the database itself works | **The same database, in place** | Stays live |
  | **The database itself** (terminated, unusable, or its tenancy in trouble) | **A fresh Autonomous Database,** which becomes the live one | Kept until the new one is checked, then deleted |

- **In place, one service:** import only its schema, with `TABLE_EXISTS_ACTION=REPLACE`. The other schemas and Keycloak keep running.
  - Expected errors: `ORA-31684` (the user already exists), and on Autonomous Database also `ORA-39111` (its password history skipped). So "completed with 2 error(s)" on Autonomous Database, 1 on Oracle Free. Any other error is a failure.
  - **A service's runtime user's grants are object grants on its tables** (ADR 0002, revision 2026-12-23, #224). They're in the schema's export: `REPLACE` drops each table and creates it again with the dump's grants. Check them in `dba_tab_privs`, against the dump's fingerprint (`object grants`).
    - **A dump older than a migration that changed them** brings back that dump's grants, and the schema's history from before the change. So after a restore in place, run the release's migrations (`migrate apply`): it applies again each file the dump's history lacks, grants and revokes included, and each applies cleanly a second time (ADR 0003, revision 2026-12-23). Until it runs, the service may lack a grant: on Oracle Free (2026-12-22), whoami and pages restored in place from a dump taken before `svc_whoami/004` and `svc_pages/005`, whoami's runtime user couldn't read `notes` (`ORA-00942`) until the next run, which applied those 7 files again, the revokes finding nothing to revoke, and left the grants as before the restore.
    - **Keycloak's runtime user's grants are still schema privileges** (ADR 0004, revision 2026-12-23), held by that user, not in the schema's export: `REPLACE` leaves them in place. Check them in `dba_schema_privs`.
  - System-generated names change: constraints, their indexes, and the identity sequence. The identity restarts at the highest ID plus 1. Compare objects by table and type, not by name.
  - A dump taken by hand for it sets an `ENCRYPTION_PASSWORD`, as the nightly job does. Without one, Data Pump warns `ORA-39173` and writes the data unencrypted.
  - Tested on Oracle Free (S5) and on Always Free (#54, 2026-12-16). Production's step-by-step runbook is #184.
- **Into a fresh database:**
  1. Create it, in the second Always Free slot. Give it read-only access to the bucket through a dynamic group of its own, and the VM's address on its access list.
  2. Run the admin folder alone with the release's runner (`migrate apply --admin-only`, with the deployer's settings), then, as ADMIN, import the latest backup, with the dump password's version its `<name>.version` names, from Vault by its number or from the password manager. Run the drill's checks (below), and a full migration run, which must find nothing to apply.
  3. Point the services and Keycloak at it. Its address is new, so each connection string changes. The passwords don't: the service and Keycloak accounts come back from the backup with their old ones. Keycloak runs as its runtime user in validate-only mode (ADR 0004).
  4. Keep the old database, if it still exists, until the new one is checked. It may still hold data written since the last backup, which can be copied out, and it shows what went wrong.
  5. Then delete it. Always Free allows 2 databases, so while both exist, there is no slot for drills.
  6. Nothing to recreate by hand: the admin folder makes the keep-alive user (ADR 0001), with its password from Vault. Run the keep-alive once on the new database (`sudo systemctl start namuroh-keepalive`).
  7. Give the new database write access to the bucket, so its nightly job can upload. The dynamic group `namuroh-db` matches the old database's ID (`infra/iam.tf`), so it needs a Terraform apply that names the new one. Until then, its uploads fail, and the stale-backup alarm fires after 30 hours.

**Restore drills** go into the environment's second Always Free slot, created for the drill and deleted afterward.
- The drill database reads the bucket through a dynamic group of its own, with `OBJECT_INSPECT` and `OBJECT_READ` only.
- A drill passes when:
  - every table's rows (count and a hash of the contents), users, system grants, schema grants, quotas and objects match the source;
  - the service's runtime user signs in with its password and writes a row;
  - the test user signs in through Keycloak running on the restored database, with the same `namuroh_uid`.

**Production's job** (revision 2026-12-14):
- **Nightly, at 3:30 am Pacific** (decided 2026-12-14, #56, #59). The scheduler follows `America/Los_Angeles`, so the hour holds across daylight saving. Up to a day of data can still be lost.
- **It shares the migrations' run lock** (decided 2026-12-14, #59), the user lock `NAMUROH_MIGRATE` (ADR 0003), so a backup never catches a schema halfway through a migration.
  - **A migration holds it:** the backup tries again in 15 minutes.
  - **The backup holds it:** the runner waits its 30 seconds and fails, and the deployer tries again 5 minutes later.
- **It starts only with room** (ADR 0010, #60): at least 6 free sessions, or it tries again in 15 minutes. It gives up 6 hours past its time, when the outside check alerts.
- **Retention in two tiers** (decided 2026-12-14, #49):
  - Each night's dump goes under `nightly/`, kept 30 days.
  - The first good dump of each month also goes under `monthly/`, kept 365 days.
  - The job finds out whether this month's is there by listing `monthly/`, which it may. So a failed night on the 1st doesn't lose the month.
  - The bucket's lifecycle rules delete each folder's old dumps: 30 nightly and 12 monthly at any time, about 290 MB at today's size.
  - **Why:** a problem noticed late, after weeks or months nobody looked, still has a backup from before it.
- **The dump password** is a Vault secret, `db-backup-dump` (ADR 0013), with each version also in the password manager for restores. Each deploy's migration run stores Vault's current version in `db_backup`'s table, with its version number, when it differs from the newest row's (revision 2026-12-16, #169). Each password is kept as long as its dumps: a year, for the monthly ones.
- **Each dump names its password's version** (revision 2026-12-16, #169; `migrations/_admin/029`–`031`): the job records the newest row's version in `backup_log.password_version`, and uploads it as `<name>.version`, the number alone, beside the dump and before it. Not in the fingerprint, which the drill compares key by key. Object metadata was considered: `DBMS_CLOUD.PUT_OBJECT` takes none, and `SEND_REQUEST` would load the whole dump into a BLOB.
- **The outside check** (decided 2026-12-14, #50; ADR 0015):
  - **What it measures:** an hourly timer on the VM reads the newest dump's time from the bucket, which the VM may list but not read, and posts its age as the metric `backup_age_hours`. Hourly, not daily: an alarm on a value posted once a day either clears a day late or flaps (revision 2026-12-14, as built).
  - **When it alerts:** the alarm fires at 30 hours, 6 past the next night's run, or when the age stops arriving for 3 hours.
  - **A dead VM** fires the deployer's own absence alarm (ADR 0015).
- **Tested first on namuroh-dev,** from namurim, as S5 was: the same migrations and job, into `qweezy`'s bucket. Production's first night is watched by the outside check.
- **As built** (revision 2026-12-14; `migrations/_admin/012`–`022`, `deploy/deployer/backup-age.sh`):
  - **`db_backup` is a schema-only account** (`NO AUTHENTICATION`): nobody can sign in as it, so it has no password at all. Its job runs as it regardless.
  - **Its export role depends on where it runs:** `DATAPUMP_CLOUD_EXP` on Autonomous Database, `DATAPUMP_EXP_FULL_DATABASE` on Oracle Free, where the cloud role exists but fails (`ORA-39006`).
  - **`SELECT_CATALOG_ROLE` and `EXECUTE_CATALOG_ROLE`** carry the session count and the run lock, which SYSTEM can't grant directly. They add little to what the export role already holds.
  - **The procedure reaches what only roles carry through dynamic SQL,** since stored code compiles without roles. It's invoker's rights, which S5 showed works.
  - **What exists only on Autonomous Database** (`DBMS_CLOUD`, the resource principal) is granted in blocks that do nothing on Oracle Free. So the same migrations run in CI, locally and in production.
  - **Each run leaves a row in `db_backup.backup_log`:** done, retry and why, or failed and why, with Data Pump's own error lines.

**The pre-upgrade backup** (revision 2026-12-17, #206; `migrations/_admin/032`–`033`, `tools/migrate/migrate.py pre-upgrade-backup`):
- **The same procedure as the nightly,** with four parameters, each defaulting to the nightly's: a list of SVC_ users, the bucket's folder, the dump's name, and whether to retry. So the dump is made, encrypted, labeled and uploaded by the code that runs every night. Rejected: a separate procedure, whose cloud-only steps would first run at an upgrade.
- **Keycloak's schema and its runtime user alone,** as `pre-upgrade/keycloak-<schema's version>-<time>`, with `.log`, `.json` and `.version`. The fingerprint covers only what the dump holds (`db_backup.fingerprint`'s schema list).
- **The run lock and 6 free sessions, as the nightly,** but no retry: the deployer waits, and tries again at its next run.
- **Kept 90 days,** by its own lifecycle rule. Well inside the dump password's year.
- **The outside check ignores it:** it lists `nightly/` and `monthly/` only, so a backup of one schema never hides a stopped nightly job.
- **The restore, in place:** Keycloak stopped and the deployer's timer too; every table `SVC_KEYCLOAK` owns dropped, since an import replaces only the tables in the dump and one an upgrade added would fail the next owner run; then `SVC_KEYCLOAK` imported from the dump. Expected errors as in "In place, one service". Production's runbook is #184.

**The drill, scripted** (revision 2026-12-15, #51):
- **It runs on production's VM, on a systemd timer beside the deployer** (decided 2026-12-15).
  - The VM already holds what the drill needs: Docker, the release's signed images, the dump password and Keycloak's secrets from Vault, and an instance principal. So no new credential exists anywhere.
  - Rejected: running it by hand from the Mac, which isn't on a schedule; and a GitHub Actions schedule, which needs an OCI key stored outside OCI.
- **Its own compartment, `namuroh-drill`,** holds nothing but the drill's database. Terraform makes it, with:
  - **the VM's only new grant:** `manage autonomous-databases` in `namuroh-drill`. It can create and delete databases there and nowhere else; production's database stays out of its reach.
  - **a compartment quota:** every paid Autonomous Database size zeroed, and `adb-free-count` set to 1. So the VM can create one Always Free database there, and nothing that costs money. Oracle documents both quotas but not the two combined, so the build tests it before relying on it.
  - **a dynamic group matching any Autonomous Database in `namuroh-drill`,** with `OBJECT_INSPECT` and `OBJECT_READ` on the backup bucket. Each drill's new database can read backups at once, with no group made per drill.
- **The fingerprint** (decided 2026-12-15). Production keeps changing after the backup, so the copy can't be compared with the live database.
  - Each night the job takes one SCN. The export uses it (`FLASHBACK_SCN`, in place of `FLASHBACK_TIME`), and so does a fingerprint taken as of that SCN.
  - The fingerprint holds each exported table's row count and an order-independent hash of its rows, and the exported users, system and schema grants, quotas and objects; and object grants on the service schemas' objects to their users (revision 2026-12-18, ADR 0020: the pages service's runtime user writes `pages` through one, the first).
  - It's uploaded next to the dump, as `<name>.json`, under both `nightly/` and `monthly/`.
  - The drill computes the same fingerprint on the copy, with the same function, and compares.
- **A run, monthly** (decided 2026-12-15), on the 2nd at 5:00 am Pacific, restoring the newest nightly backup:
  1. Delete any database an earlier run left in `namuroh-drill`.
  2. Create `namuroh-drill`: Always Free, Transaction Processing, production's version, TLS without mTLS, admitting only the VM's address. Its ADMIN password is random, made for the run and never stored.
  3. Run the admin folder alone with the release's runner, its backup job off and with no bucket, so the copy never writes to production's backups. Then, as ADMIN on it, fetch the newest `nightly/` dump, its fingerprint and its `<name>.version` through its resource principal. The VM reads exactly that version of the dump password from Vault (`--version-number`), or the current one for a dump made before #169, saying so, and the import uses it.
  4. Run the checks (below), and last a full migration run, which must find nothing to apply (#52).
  5. Delete the database, whether the checks passed or not.
  6. Post the result (below).
- **Sign-in is checked on the copy only** (decided 2026-12-15):
  - Production's realm holds a user `drill`, disabled and with no password. It's in the realm file, so every deploy keeps it that way.
  - The drill runs the release's Keycloak image against the copy, as Keycloak's runtime user, validate only, with no realm import, on a Docker network of its own.
  - Through that Keycloak's admin API, as the bootstrap admin, whose password the copy carries, it enables `drill`, gives it a random password, and adds a temporary client allowing password sign-in. None of these exist in production.
  - Rejected: a standing test user and password-login client in production, as S5 had, which would leave a permanent password-login path into it.
- **A drill passes when:**
  - the copy's fingerprint matches the backup's;
  - whoami's runtime user signs in to the copy with its password and writes a row, through its object grants on `notes` (revision 2026-12-23, #224);
  - quake watch's runtime user signs in to the copy, reads `quakes` and `feed_state`, and updates `feed_state` in a transaction it rolls back; its object grants match the fingerprint's (revision 2026-12-19, ADR 0022);
  - the lottery calculator's runtime user signs in to the copy, reads `rule_versions`, and updates `feed_state` and adds a jackpot in a transaction it rolls back; it's refused a write to `tiers` and to `schema_migrations`, and a delete of a jackpot; its object grants match the fingerprint's (revisions 2026-12-22 and 2026-12-31, ADR 0025);
  - `drill` signs in through the copy's Keycloak, and the token's `namuroh_uid` is `drill`'s ID;
  - the copy's Keycloak serves the same signing keys as production's.
- **It alerts through ADR 0015's channel.**
  - Each run posts `drill_ok`, 1 or 0, and records the same result in `drill-result` on the data volume, beside `drill-passed`. The hourly backup check posts that file as `drill_last_ok`. **The alarm "the restore drill failed" reads `drill_last_ok`, so it stays firing until a drill passes** (revision 2026-12-19). It fires at the first hourly check after a failing drill, and clears within two hours of a pass.
    - **Why:** the alarm read `drill_ok`, which the drill posts once a run. On 2026-12-18 it fired at 11:48 and went back to OK at 12:57, because its 1-hour window had emptied, with the drill still failing. In effect it was a one-shot notice. After that, only "no passing restore drill in 35 days" was watching, for up to a month.
    - `drill_ok` stays as the drill's own record of each run, for history. No alarm reads it.
    - No result yet (no drill since this was installed) posts nothing. The data volume not mounted posts nothing either, and the drill can't record anything there. `drill_age_days` covers both cases. A file holding anything but 0 or 1 posts 0.
    - "No passing restore drill in 35 days" is unchanged: `drill_age_days`, from `drill-passed`, or `drill-installed` before the first pass.
  - The time of the last passing drill, and of the drill's first install, live on the data volume (`/data/namuroh-deployer`), not with the deployer's state on the boot volume. They describe the database and its backups, not the VM, so a rebuild keeps them: before, a rebuild restarted the age from the reinstall, and a drill failing for weeks before a rebuild would have gone unseen for up to another month (#165, found by the VM-loss trial of 2026-12-16). The hourly backup check posts the age since the last pass, or since the first install before one, as `drill_age_days`. Above 35, the alarm "no passing drill in 35 days" fires. That also catches a timer that stopped, and the check's own absence alarm covers the check.
  - The data volume is mounted `nofail`. Only the deployer's install makes the folder, once the volume is mounted, so the folder missing means the volume isn't. The drill then fails at its start (`drill_ok` 0), and the check posts an age of 9999, never one counted from anything else.
  - *Considered (#165):* keeping the last pass outside the VM, as an object in the backup bucket or as the last `drill_ok` 1 in Monitoring. Rejected: the VM may only inspect the bucket, and asking Monitoring adds an hourly remote query that depends on how long Monitoring keeps data. The data volume already outlives the VM by design.
  - *Considered (revision 2026-12-19):* document the alarm as a one-shot notice, in `deploy/README.md` and the alarm's body. Rejected: a failing drill would then go unwatched from an hour after the failure until the 35-day alarm, which can be a month.
  - *Considered (revision 2026-12-19):* a longer window on `drill_ok`, such as 35 days. Rejected: the alarm would stay firing for that long after a later drill passed, since the old 0 stays in the window.
  - *Considered (revision 2026-12-19):* the alarm on both metrics, so it also fires at once, within a minute of the failing run instead of up to an hour later. Rejected for now: two streams in one query make its behavior harder to read, and a monthly drill gains little from that hour.
- **It gives way to a real restore.** The drill holds Always Free's second slot for about 10 minutes a month. A restore into a fresh database first deletes any database in `namuroh-drill`.
- **What the VM gains** is creating and deleting one Always Free database in a compartment of its own. The copy holds production's data, but the VM can already read it: it holds the dump password and every service's password.
- **Checked when it's built:**
  - the quota allows one Always Free database and refuses a paid one. *Tested 2026-12-15 in `qweezy`:* a paid database was refused, and an Always Free one created;
  - a database deleted from `namuroh-drill` frees its slot in time for the next run. *Tested 2026-12-15 in `qweezy`:* a new Always Free database was accepted moments after the last one showed Terminated;
  - keycloak-config-cli, given one user in the realm file, leaves every other user alone.

## Evidence

S5, 2026-12-10. Locally on a Mac (arm64, Docker, Oracle Free 23.26.4); in the cloud on namuroh-dev (Always Free, 26ai), run from namurim.

| Pass item | Result |
|---|---|
| Data Pump from SQL alone | Export, import, and files copied in and out of `DATA_PUMP_DIR` over ordinary connections, in both places |
| Identical data | Local full restore: every table's rows, users, grants, quotas and objects identical. Cloud drill: the same, for 104 tables and 36,754 rows |
| A working sign-in | Locally: alice, same user ID, and both Keycloaks publish the same signing keys. Cloud drill: alice, same `namuroh_uid`, through Keycloak on the drill database |
| One moment while a service writes | The restore held exactly the 11,619 rows committed by the export's SCN, while 23,856 rows were committed during the export |
| Encryption (step 4) | Oracle Free: `ORA-00439: feature not enabled`. Always Free: works. The encrypted file shows none of the strings the plain one shows (`alice`, Keycloak's table names). Without the password: `ORA-39174`; with a wrong one: `ORA-39176` |
| Scheduling (step 3) | As `db_backup`: an anonymous block and an invoker-rights procedure succeed, a definer-rights procedure fails (`ORA-31631`), in both places |
| Object Storage | The nightly job, end to end, in 71 s, leaving nothing in `DATA_PUMP_DIR`. The database's delete was refused, and the object stayed. A downloaded copy matched the bucket's MD5 |
| Restoring onto Oracle Free | Refused: `ORA-39405` (time zone file 47 into 46) |
| One service in place, locally | `svc_go` identical to the source again after half its rows were deleted; its runtime user kept its grants; Keycloak kept serving sign-ins |
| One service in place, Always Free (#54, 2026-12-16) | namuroh-dev: whoami's schema identical again after half of its 302 notes were deleted. Users, grants and quota unchanged. A second session read Keycloak's schema every 0.5 s through the import: 37 reads, no errors. Export 72 s, import 12 s |
| Pre-upgrade backup and rollback, Oracle Free (#206, 2026-12-17) | Keycloak 26.8.2 backed up in 92 s while it ran, upgraded to 26.8.3, then rolled back: 102 tables dropped and imported in 60 s, only `ORA-31684`, the fingerprint matched, a user written after the backup gone, and 26.8.2 ran on it, every sign-in check passing, no index warning |
| Its waits, Oracle Free (`backup_check.py`) | The run lock taken, or too few sessions: fails at once, no retry. A wait that runs out fails; the backup finishes on its own |

**Times and sizes:**

| | Oracle Free, locally | Always Free |
|---|---|---|
| Source | `svc_go` (10,000–34,000 rows) and Keycloak with S3's realm | `svc_go` and Keycloak with S2's realm, 68 MB of segments |
| Export | 36–40 s | About 73 s; 123 s the first time |
| Dump | 6.3–7.4 MB, uncompressed | 34.6 MB plain; 7.0 MB compressed, with or without encryption |
| Nightly job, with the upload | | 71 s |
| Import | 26 s; one schema in place, 18 s | 69 s; one schema in place, 12 s (#54) |
| Drill, from the download to the sign-in | | 94 s, plus about 3 minutes to create the database |

The times are mostly Data Pump's fixed cost of starting a job.

**Production's job on Oracle Free** (revision 2026-12-14, `tools/migrate/backup_check.py`, run by `apply-check.sh` and CI), 12 checks:
- The job is daily at 3:30 `AMERICA/LOS_ANGELES`, owned by `db_backup`, and off locally.
- `db_backup` has no password.
- A run, as `db_backup` through a scheduler job, exports every `SVC_` schema and its users, and its log says it completed.
- While a migration holds the run lock, it records "retry" and schedules itself 15 minutes later; the same without 6 free sessions.
- Six hours past its time, it records "failed …; gave up" and schedules nothing more.
- The runner stores the dump password with its version: 019's row has none, the runner's row is the newest; a run without a bucket names no version (#169).

Encryption, compression, the upload and the monthly copy can't run on Oracle Free. They wait for namuroh-dev.

**The drill's result, kept until the next drill** (revision 2026-12-19): `deploy/deployer/drill-test.sh` (28 checks, 3 new and 1 extended): a run that fails records 0, a pass records 1, a later failure replaces it with 0, and with no data-volume folder nothing is recorded anywhere. `deploy/deployer/backup-age-test.sh` (80 checks, 6 new): no result posts nothing; a failure posts `drill_last_ok` 0 every run until the next drill; a pass posts 1; anything else posts 0. Mutations, each caught: `drill.sh` not writing `drill-result` (drill-test.sh, 3 checks fail); `drill_last_ok` dropped from the hourly check's posts (backup-age-test.sh, 4 checks fail).

## Consequences

- **"Backup-only" is a separate account, not a narrow one.** `DATAPUMP_CLOUD_EXP` includes `SELECT ANY TABLE`, `FLASHBACK ANY TABLE` and `EXECUTE ANY PROCEDURE`, among others. What the account gains is that its password is in no job and on no VM.
- **A restore needs an Autonomous Database.** That means the second Always Free slot, or a new database. There is no offline restore onto a local Oracle Free while its time zone file trails Autonomous Database's.
- **A copy outside `namuroh` is now possible, since dumps can be encrypted, but restoring from it is not.** It could only be restored into a new database in `namuroh`, since production data never leaves that tenancy.
- **Storage is small:** about 210 MB for 30 nights at today's size, against a free 10 GB of Standard storage.
- **Up to a day of data can be lost:** whatever was written after the last nightly backup. Backing up more often costs little at today's size: each export takes about 70 s and 7 MB.
- **The first drill after #224's deploy may fail its last check** (revision 2026-12-23) if it restores a nightly dump taken before the deploy: the release's runner then finds `svc_whoami/004`–`008` and `svc_pages/005`–`006` to apply, so "a full migration run finds nothing to apply" fails, as the first drill after quake watch's deploy would have (ADR 0022). The drill runs on the 2nd at 5:00 am Pacific and restores that night's 3:30 am dump, so only a deploy between the two would see it.
- **The nightly job takes 3 of the database's 30 sessions** for about 85 s: the scheduler's, and Data Pump's master and worker. A profile can't cap them. They come out of the services' shared sessions, so the job starts only when enough are free and tries again 15 minutes later otherwise (ADR 0010).

## Open for Phase 1

- **Retention:** the bucket's lifecycle rule, and how many nightly backups to keep. Also a check that the database can't overwrite an object; `OBJECT_OVERWRITE` isn't granted, but that is untested. *Decided (revision 2026-12-14):* two tiers; see Production's job. *Tested 2026-12-14 on namuroh-dev,* with production's grants: the database's overwrite and delete were both refused (`tools/migrate/backup_check_adb.py`).
- **The outside check** that the newest backup is recent: what runs it, and how it alerts. *Decided (revision 2026-12-14):* see Production's job.
- **The drill's schedule, and scripting it** with the OCI CLI or Terraform instead of the console: create the database, its dynamic group and policy, restore, check, terminate. *Decided (revision 2026-12-15):* see The drill, scripted.
- **ADMIN's record of the admin folder after a restore into a fresh database:** export it with the nightly dump, keep it in a schema the dump carries, or make the admin folder's files safe to apply again. *Decided (revision 2026-12-15, #52):* none of these; the admin folder runs first, then the import. See What is backed up. *Tested on Oracle Free* (`tools/migrate/restore_check.py`, in `apply-check.sh`).
- **The new database's write access after a restore into a fresh one** (step 7): how Terraform takes over a database made in the console, or whether the restore should make it through Terraform. Found while writing revision 2026-12-15 (#52); untested.
- **Whether `db_backup` can be locked** (`ACCOUNT LOCK`) while its job still runs. Untested.
- **An in-place restore on Autonomous Database.** S5 tested it on Oracle Free only.
- **Keeping the old addresses after a restore into a fresh database,** for example with the console's "Rename database". Untested.
- **How often to back up,** given that up to a day of data can be lost. *Decided (revision 2026-12-14):* nightly, for now.
- **Rotating the dump password.** Each dump needs the password it was made with, so each password is kept as long as its dumps. *Decided (#57):* old versions stay in Vault and the password manager at least 366 days past the first dump made with the new one. Runbook: `deploy/README.md`, "Rotating the dump password". *Revised (2026-12-16, #169):* a rotation is a new Vault version, then a deploy: the migration runner stores it with its version number whenever that differs from the newest row's, so there's no per-rotation migration and no order to get wrong, and promoting the previous version back, then a deploy, undoes it. Each dump names its version beside it; the drill and a restore read exactly that one, so the drill opens any dump across a rotation. A dump made before #169 has no label, and falls back to the current version. Rejected: a hash of the password beside each dump, which also matches versions but puts a derivative of the secret beside the ciphertext.
- **A copy outside `namuroh`:** whether to keep one, where, and how it gets there without a `qweezy` credential in production's database.
- **The job's hour,** and what happens when it overlaps a migration. *Decided (revision 2026-12-14):* see Production's job.
