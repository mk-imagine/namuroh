# S5 — Backups and restore for all data (spike, throwaway)

> **Archived.** This spike's code is under the tag `archive/spike-s5` (`git checkout archive/spike-s5`), and isn't reused in v2. The Run steps below need that checkout.

See `docs/PHASE_0_SPIKES.md`, S5. Not carried into Phase 1.

**Status (2026-12-10):** passes, locally and on Always Free.
- Data Pump, run from SQL alone, backs up a service schema and Keycloak's, users and grants included.
- **A restore drill passes on Always Free, in 94 s.** A second Always Free database fetched the nightly backup from Object Storage through a read-only resource principal and imported it with its password. It is identical to the source, and the test user signs in through Keycloak running on it with the same `namuroh_uid`. The same holds locally on Oracle Free, which also checked that the signing keys survive.
- An export taken while a service writes holds exactly the rows committed at one moment.
- **On Always Free, the whole nightly job runs inside the database** as a backup-only user, in 71 s:
  - it exports encrypted and compressed;
  - it uploads to Object Storage through the database's resource principal, so no secret is stored anywhere;
  - it deletes its local copy.

  The database can't delete what it uploaded.
- **Step 4: Always Free encrypts and compresses Data Pump files.** Compression takes 34.6 MB to 7.0 MB. The encrypted file shows nothing in plain text, and it restores only with its password.
- One service can be restored in place while Keycloak keeps running on the same database.
- **A cloud backup can't be restored into Oracle Free:** Always Free's time zone file is version 47, the newest Oracle Free image (23.26.4) has 46, and Data Pump refuses the import (`ORA-39405`). Restore drills go into an Autonomous Database.

## Run

Locally:

```sh
./run.sh   # everything, in Docker, from empty databases; results in out/results.txt (about 7 minutes)
```

The cloud half runs on namurim, whose address is on namuroh-dev's access list, and which holds S1's and S2's `.env.cloud`. As the `agent` user, in `spikes/s5`:

```sh
./cloud-env.sh            # once: writes .env and .env.cloud from S1's and S2's, printing key names only
./run-cloud.sh            # exports, the backup user's job, encryption, restores into Oracle Free (about 13 minutes)
./run-cloud-storage.sh    # the nightly job with Object Storage (about 4 minutes)
./run-drill.sh <object>   # the restore drill into a second Always Free database (about 2 minutes)
```

The drill needs that database first. It was created in the console as `namuroh-drill` (Always Free, Transaction Processing, 26ai, compartment `namuroh-dev`), allowing only namurim's and the Mac's addresses, without mTLS. Its ADMIN password went to namurim over ssh stdin, into `.env.drill` with `DRILL_DSN` (namuroh-dev's connect string with the database name swapped). After the drill, the database was terminated and `.env.drill` deleted.

Object Storage also needs, in `qweezy`: the bucket `namuroh-dev-backups` (compartment `namuroh-dev`); the dynamic group `namuroh-dev-db`, whose rule matches namuroh-dev's OCID; and the policy `namuroh-dev-db-backups`, in `namuroh-dev`:

```
Allow dynamic-group 'Default'/'namuroh-dev-db' to {OBJECT_INSPECT, OBJECT_READ, OBJECT_CREATE} in compartment namuroh-dev where target.bucket.name = 'namuroh-dev-backups'
```

The drill database reads through its own dynamic group, `namuroh-dev-drill` (its OCID), and the policy `namuroh-dev-drill-restore`:

```
Allow dynamic-group 'Default'/'namuroh-dev-drill' to {OBJECT_INSPECT, OBJECT_READ} in compartment namuroh-dev where target.bucket.name = 'namuroh-dev-backups'
```

`.env` holds every password, generated and never committed. `run.sh` needs these keys: `ADMIN_PASSWORD`, `SVC_GO_PASSWORD`, `SVC_RUST_PASSWORD`, `SVC_GO_APP_PASSWORD`, `SVC_RUST_APP_PASSWORD`, `KEEPALIVE_PASSWORD`, `SVC_KEYCLOAK_PASSWORD`, `SVC_KEYCLOAK_APP_PASSWORD`, `DB_BACKUP_PASSWORD`, `KC_ADMIN_PASSWORD`, `S3_TEST_PASSWORD`, `S3_STANDIN_PASSWORD`, `S3_GATEWAY_SECRET`, `S3_CHECK_SECRET`, `S3_BROKER_SECRET` and `DUMP_PASSWORD`.

## Layout

- `compose.yaml`: two Oracle Free databases, `db` (the source) and `db2` (an empty target), with nothing published to the host.
  - `keycloak` runs on the source as its owner and imports S3's realm (alice, the `s3-check` client).
  - `keycloak2` runs on the restored target as ADR 0004's runtime user, validate only, with no realm import. Everything it knows comes from the restore.
- `migrate.sh`: S1's runner with S1's and S2's migrations, plus this spike's backup user (`migrations/_admin/006` and `007`).
- `tool/s5.py`: every step, over ordinary database connections only, as Autonomous Database requires:
  - `export` and `import`: Data Pump through `DBMS_DATAPUMP`, schema mode, in `DATA_PUMP_DIR`.
  - `fetch` and `put`: copy a file out of `DATA_PUMP_DIR` (a `BFILE`) or into it (`UTL_FILE`), 32 KB per call.
  - `compare`: every table's rows (count and a hash of the contents), plus users, system and schema grants, quotas, objects and identity columns.
  - `app-check`, `signin` and `keys`: the restored database in use. The runtime user inserts a row with its old password; alice signs in through a Keycloak; the two Keycloaks publish the same keys.
  - `writer` and `consistent`: rows committed during an export, then the restore checked against the source as of the export's SCN.
  - `schedule`: the export as a scheduled job owned by `db_backup`, three ways.
  - `damage`: deletes half of `svc_go`'s rows in the target, as a bad migration would.
- `run.sh`: every check, in order.
- The cloud half:
  - `compose.cloud.yaml` makes namuroh-dev the source (over TLS without a wallet), with ADMIN in place of SYSTEM, and S2's client and test user for the sign-in check.
  - `cloud-env.sh` writes its env files.
  - `migrations/_admin_cloud/`: `008` grants `DBMS_CLOUD` to `db_backup`; `009` enables the resource principal for ADMIN and `db_backup`. On the cloud, `006` grants `DATAPUMP_CLOUD_EXP` in place of `DATAPUMP_EXP_FULL_DATABASE`.
  - More `tool/s5.py` commands:
    - `probe`: what the database offers;
    - `set-dump-password`: stores the dump password in `db_backup.backup_secret`;
    - `backup-job`: the nightly job, run once;
    - `objects`, `delete-object` and `download`: the bucket;
    - `cleanup`: empties `DATA_PUMP_DIR`.

    `import` and `compare` take `--remap-tablespace DATA:USERS`.
  - `compose.drill.yaml` makes the drill database the target, and runs the restored Keycloak on it; `target-download` has the target fetch a backup through its own resource principal.
  - `run-cloud.sh`, `run-cloud-storage.sh` and `run-drill.sh` run the checks.

## Results, local (2026-12-10, Mac arm64, Docker)

From `out/results.txt`, one run from empty databases. The source holds `svc_go` (10,000 rows to start) and Keycloak's schema with S3's realm, 104 tables in all. Each restore goes into a new, empty database.

| # | Check | Result |
|---|---|---|
| 2 | Full restore: export, copy out and in over SQL, import | Every table's rows identical; users, system grants, schema grants, quotas and objects identical |
| 2 | The restored database in use | The runtime user signs in with its old password and inserts a row. The restored Keycloak, as its runtime user in validate-only mode, is ready in 6 s; alice signs in with the same user ID, and both Keycloaks publish the same 2 keys |
| 3 | Export with a password, and compressed | Not possible on Oracle Free: `ORA-00439: feature not enabled: Dump File Encryption` (and `Dump File Data Compression`) |
| 4 | Export while a service writes (23,856 rows committed in 50 s) | The restore holds exactly the 11,619 rows committed by the export's SCN |
| 5 | A scheduled job owned by `db_backup` | An anonymous block and an invoker-rights procedure succeed. A definer-rights procedure fails: `ORA-31631: privileges are required`. The job's file restores identically, and alice signs in through it |
| 6 | Restore `svc_go` in place, after deleting half its rows (16,928), while Keycloak runs on the same database | `svc_go` identical to the source again; its runtime user keeps its grants; alice still signs in. The import reports one expected error, `ORA-31684: Object type USER:"SVC_GO" already exists` |

**Times and sizes:**

| | |
|---|---|
| Export | 36–40 s (Data Pump's own log: 32–36 s) |
| Import, everything | 26 s (log: 22 s) |
| Import, one schema in place | 18 s (log: 15 s) |
| Copy out or in over SQL, 32 KB per call | 0.1 s or less locally |
| Dump file | 6.3 MB with 10,000–11,600 service rows; 7.4 MB with 33,900. About 5.8 MB is fixed: Keycloak's schema and the definitions, before any service data |
| `tool` image | 217 MB (Python and python-oracledb) |
| Memory | Each Oracle Free database about 2 GB; each Keycloak 550–625 MB |

The times are almost all Data Pump's fixed cost of starting a job; the data itself is small. The Always Free database will give its own numbers.

## Results, cloud (2026-12-10, namuroh-dev from namurim)

From `out/results-cloud.txt` and `out/results-cloud-storage.txt` on namurim. namuroh-dev holds S1's `svc_go` and S2's Keycloak schema: 104 tables, 36,754 rows, 68 MB of segments, almost all Keycloak's (S2's sessions).

| Check | Result |
|---|---|
| Exports as ADMIN | Plain 34.6 MB; with a password 34.7 MB; compressed 7.0 MB; both 7.0 MB. Each about 73 s (Data Pump's log: 69 s); the first plain export of the session took 123 s |
| Plain export's log | `ORA-39173: Encrypted data has been stored unencrypted in dump file set`: the database's storage is encrypted, and the dump isn't |
| Plain text in each file | Plain: `alice` 2 times, `USER_ENTITY` 36, `CREATE TABLE` 6. Encrypted and compressed: none of them |
| Scheduled job as `db_backup` with `DATAPUMP_CLOUD_EXP` | An anonymous block and an invoker-rights procedure succeed in 72 s, the same size as ADMIN's export. A definer-rights procedure fails: `ORA-31631` |
| Import of the encrypted file | Without the password: `ORA-39174: Encryption password must be supplied`. With a wrong one: `ORA-39176: Encryption password is incorrect` |
| Import into Oracle Free with the password | Refused: `ORA-39405: Oracle Data Pump does not support importing from a source database with TSTZ version 47 into a target database with TSTZ version 46`. The same for the backup user's file |
| The nightly job (export encrypted and compressed, upload, delete the local copy), as `db_backup`, scheduled | `SUCCEEDED` in 71 s. 7.0 MB object plus its 9.8 KB log in the bucket; nothing left in `DATA_PUMP_DIR` |
| The database deletes the object | Refused: `ORA-20404: Object not found` (OCI answers 404 to a refusal); the object is still there |
| Download from the bucket | 0.4 s; its MD5 matches the bucket's checksum |
| Copy out over SQL, to namurim | 34.6 MB in 4.3 s, about 8 MB/s |

**The restore drill** (`out/results-drill.txt`), into `namuroh-drill`, a second Always Free database created for it, from the nightly backup in the bucket:

| Step | Result |
|---|---|
| The drill database fetches the object through its own resource principal (read-only policy) | 7.0 MB in 1 s, on the first try, minutes after the dynamic group was created |
| Import with the dump password (no tablespace remap: both are `DATA`) | `COMPLETED` in 69 s (log: 56 s) |
| Compare with namuroh-dev | Every table's rows identical (104 tables, 36,754 rows); users, system grants, schema grants, quotas and objects identical |
| The runtime user | Signs in with its old password and inserts a row (next ID: the highest plus one) |
| Keycloak on the drill database, as its runtime user, validate only, no realm import, from namurim | Ready in 11 s; alice signs in through it with the same `namuroh_uid` |
| The whole drill, from the download to the sign-in | 94 s |

**Sessions,** for the connection budget, on namuroh-dev from the Mac (`measure-sessions`, `session-limit`, `profile-limit`, `backup-cap`):

| Check | Result |
|---|---|
| The limit | `sessions` is 30. With 30 open, the 31st connection was closed by the database: `DPY-4011: the database or network closed the connection`, with no Oracle error |
| What counts | Every user session: client connections, a scheduler job's session, Data Pump's master and worker, and Oracle's own scheduler jobs (one, as SYS, in three of the runs) |
| The nightly job | 3 sessions more than before, for 84 s: the scheduler job (under the job's creator), Data Pump's master and its worker (under `db_backup`) |
| An export job due while all 30 are taken | Doesn't start, and nothing records it: `SCHEDULED`, no run, no failure. Once sessions were free it started about 10.5 minutes after it was due, and succeeded. A first run, stopped 9 minutes after the job was due, had seen it still waiting. The same job with sessions free ran at once (83 s) |
| A profile with `SESSIONS_PER_USER 2` (`resource_limit` is `TRUE`) | A throwaway user opened 2 sessions; the third got `ORA-02391: exceeded simultaneous SESSIONS_PER_USER limit` |
| `db_backup` capped at 2, then 1, by a profile | The export job still succeeded both times (71 s), with Data Pump's 2 sessions under `db_backup`: a profile limits sign-ins, not Data Pump's sessions |

## Findings

1. **Nothing needs the database's file system.** Data Pump runs from `DBMS_DATAPUMP`, and files go in and out of `DATA_PUMP_DIR` through SQL. That is all Autonomous Database allows, so the same calls should work there; only the copy to Object Storage changes (`DBMS_CLOUD`).
2. **A dump carries the users, not just the tables.** Exported by a user with the Data Pump role, each schema comes with its `CREATE USER`, password verifier, grants and quota. A restore into an empty database needs no migrations first, and the old passwords work. **So a dump is as sensitive as the database:** it holds every password verifier, and Keycloak's client secrets and signing keys. Unencrypted copies have to stay where the database is.
3. **Keycloak restores whole.** Its user IDs and signing keys come back, so tokens issued before the restore still verify, and services' cached keys stay valid. It runs on the restored schema as its runtime user in validate-only mode, so the restore matches its own schema version. At start, it clears its brute-force expiry markers in `SERVER_CONFIG`; that is runtime bookkeeping, not data.
4. **One export is one moment, across schemas.** `FLASHBACK_SCN` or `FLASHBACK_TIME` exports every table as of one SCN, so Keycloak's users and each service's rows agree with each other, even while services write.
5. **Identity columns come back safe.** In every restore, the next ID was the highest restored ID plus one, so new rows don't collide.
6. **A backup-only user works, with five grants:** `CREATE SESSION`, `CREATE JOB`, `CREATE TABLE` with a quota (Data Pump keeps each job's state in a table in the user's own schema; without it, `ORA-31626: job does not exist`), the `DATAPUMP_EXP_FULL_DATABASE` role, and read and write on `DATA_PUMP_DIR`. The procedure forms also need `CREATE PROCEDURE`; the anonymous block doesn't.
   - `DBMS_FLASHBACK` isn't granted to `PUBLIC`, and `SYSTEM` can't grant it (`ORA-01031`), so the job asks for `FLASHBACK_TIME => SYSTIMESTAMP` instead, which needs no grant.
   - Oracle turns roles off inside definer-rights procedures, so the job must be an anonymous block or an `AUTHID CURRENT_USER` procedure.
7. **One service can be restored without touching the others.** Importing only its schema with `TABLE_EXISTS_ACTION=REPLACE` puts its tables back, keeps its runtime user's grants (the user isn't dropped), and leaves Keycloak running. A drill script must treat `ORA-31684` (the user already exists) as expected and any other error as a failure: Data Pump reports the job as "completed with 1 error(s)" either way.
8. **Oracle Free has no Data Pump encryption or compression.** Both are paid options on other editions. Autonomous Database includes them, and Always Free allows both (finding 9).
9. **Always Free encrypts and compresses its dumps.** Compression cuts the file to a fifth, and encryption adds no measurable time. With a password, the file shows nothing in plain text and won't import without it.
10. **On Autonomous Database, "backup-only" means a separate account, not a narrow one.** ADMIN can't grant `DATAPUMP_EXP_FULL_DATABASE`, only `DATAPUMP_CLOUD_EXP`, which carries `SELECT ANY TABLE`, `FLASHBACK ANY TABLE` and `EXECUTE ANY PROCEDURE`, among others. The account also needs `EXECUTE` on `DBMS_CLOUD`. Its password still never sits in a job or on a VM.
11. **The resource principal needs no stored secret,** and the policy can keep the database from destroying its backups. A dynamic group matches the one database's OCID, and the policy grants only inspect, read and create, in one bucket. So deleting old backups is for the bucket's lifecycle rules, not for the job.
12. **A restore target's time zone file must be at least as new as the source's.** Autonomous Database updates its own (version 47 now); the newest Oracle Free image (23.26.4) ships 46, and Data Pump refuses the import. So no local Oracle Free can restore Always Free's backups today, and restore drills go into an Autonomous Database: the plan's second Always Free slot.
13. **The job needs the dump password inside the database.** It's in a table that `db_backup` owns, which ADMIN can read too, and anyone who can read it can read the data directly. The password protects the files outside the database; it must also be kept outside (KeePassXC), since a lost database takes the table with it.
14. **The times are fixed costs:** about 70 s per export of 68 MB of schemas, of which the data is a small part.
15. **A drill database needs only read access, through its own resource principal.** A dynamic group for its OCID and an inspect-and-read policy on the bucket worked at once, so the drill needs no secret beyond the new database's ADMIN password and the dump password. A new Always Free database was available about 3 minutes after the create, and the whole drill took under 2 minutes after that.
16. **The 30 sessions are shared with the backup and with Oracle's own jobs,** and a full database fails quietly. A connection past the limit is dropped without an Oracle error, and a job due then waits about 10 minutes, unrecorded, before it starts. So each component's sessions need a cap, and something outside the database must notice a backup that is late.
17. **A profile can cap each user's sign-ins** (`SESSIONS_PER_USER`), so a pool set too high is refused (`ORA-02391`) instead of taking other services' sessions. It doesn't cap Data Pump's sessions, so the backup's 3 are reserved, not enforced.

## For the ADR (backups and restore drills)

Proposed, for review:
- **One nightly scheduled job in the database (`DBMS_SCHEDULER`), owned by a backup user,** rather than cron on the VM. It runs as an anonymous block, and:
  - exports every schema (each service's and Keycloak's, with their runtime users) in one job, at one moment (`FLASHBACK_TIME`), encrypted and compressed;
  - uploads the file to Object Storage through the database's resource principal;
  - deletes its local copy.

  One file restores everything or any one schema (finding 7). No admin password sits in a job or on a VM, no secret is stored for Object Storage, and the data never passes through a VM.
- **Encrypt every dump, not only copies outside `namuroh`.** A dump holds every password verifier and Keycloak's keys (finding 2), and encrypting costs nothing measurable (finding 9). The password is kept in the backup user's table, for the job, and in KeePassXC, for restores.
- **The policy lets the database create and read its backups, never delete them.** The bucket's lifecycle rules delete old ones.
- **Something outside the database checks that the newest backup is recent,** since a failed job is silent.
- **Restore drills go into an Autonomous Database** (production: its second Always Free slot, created for the drill and deleted afterward), not a local Oracle Free, which can't import a newer time zone file (finding 12). The drill database reads the bucket through its own dynamic group, with inspect and read only (finding 15). Drills use this spike's checks:
  - every table's rows, users and grants compared with the source;
  - the runtime user writing a row;
  - the test user signing in through the restored Keycloak with the same ID.

  One-service restores use `TABLE_EXISTS_ACTION=REPLACE`.

## Not yet done

1. A lifecycle rule for retention, and a check that the database can't overwrite an object either (`OBJECT_OVERWRITE` isn't granted).
2. The outside check that the newest backup is recent.
3. Whether a backup that starts with only 1 or 2 sessions free fails or waits: the session check stopped before the delayed job retried with 2 free.
4. Left in `qweezy` after the drill: the bucket with two encrypted backups (7.0 MB each, the second from `measure-sessions`) and their logs, both dynamic groups and both policies. `namuroh-drill` was terminated, so `namuroh-dev-drill` matches nothing now.
   *Cleaned up 2026-12-16 (#102):*
   - **Deleted:** the policy `namuroh-dev-drill-restore`, the dynamic group `namuroh-dev-drill`, and this spike's 4 objects (the two backups and their logs).
   - **Kept, for Phase 1's tests on `namuroh-dev`:** the bucket `namuroh-dev-backups`, the group `namuroh-dev-db` and the policy `namuroh-dev-db-backups`. namurim's migration settings point `namuroh-dev`'s backup job at the bucket, with the job off, and Phase 1's job tests of 2026-12-14 and 12-15 left their dumps there.
   - **Also kept:** Phase 1's own drill setup on dev, from 2026-12-15: the compartment `namuroh-drill` (empty), the group `namuroh-drill-db` and the root policy `namuroh-drill-db-backups`.
   - **In the database,** this spike's users, jobs and admin history are gone, replaced by Phase 1's migrations. Only the spike's `KEEPALIVE` remains, until `namuroh-dev` next runs the admin folder (see #102).
