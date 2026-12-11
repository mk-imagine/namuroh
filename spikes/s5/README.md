# S5 — Backups and restore for all data (spike, throwaway)

See `docs/PHASE_0_SPIKES.md`, S5. Not carried into Phase 1.

**Status (2026-12-10):** the local half passes; the cloud half is not done.
- Data Pump, run from SQL alone, backs up a service schema and Keycloak's, users and grants included. The restore into an empty database is identical, and the test user signs in through the restored Keycloak with the same user ID and the same signing keys.
- An export taken while a service writes holds exactly the rows committed at one moment.
- A scheduled job in the database takes the backup as a backup-only user, so no admin password sits in the job.
- One service can be restored in place while Keycloak keeps running on the same database.
- **Encryption and compression can't be tested locally:** Oracle Free has neither (`ORA-00439: feature not enabled`). Both need the Always Free database (step 4), as does the copy to Object Storage (step 1).

## Run (local only)

```sh
./run.sh   # everything, in Docker, from empty databases; results in out/results.txt (about 7 minutes)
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

## Results (2026-12-10, Mac arm64, Docker)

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
8. **Oracle Free has no Data Pump encryption or compression.** Both are paid options on other editions; Autonomous Database includes them, so step 4 has to be checked there.

## For the ADR (backups and restore drills)

Proposed, for review; the cloud half may change it:
- **One nightly Data Pump export of every schema,** each service's and Keycloak's with their runtime users, in one job, at one moment (`FLASHBACK_TIME`). One file restores everything or any one schema (finding 7), so there is no need for a file per service.
- **Run it as a scheduled job in the database (`DBMS_SCHEDULER`), owned by a backup-only user,** rather than cron on the VM. No admin password sits in a job or on a VM, the data never passes through a VM, and the database itself uploads the file to Object Storage. The cost: a failed job is silent, so something outside the database has to check that the newest backup is recent.
- **Treat every dump as secret** (finding 2). Unencrypted copies stay inside `namuroh`. A copy outside it, if step 4 shows encryption works, is encrypted with a key kept out of `qweezy` and off namurim.
- **Restore drills use this spike's checks:** every table's rows, users and grants compared with the source, the runtime user writing a row, and the test user signing in through the restored Keycloak with the same ID. Restores go into an empty database (production: its second Always Free slot, created for the drill and deleted afterward, or a local database), and one-service restores use `TABLE_EXISTS_ACTION=REPLACE`.

## Not yet done

The cloud half, which needs the Always Free database, a storage bucket and a credential for it (OCI console sign-ins):
1. Data Pump on the Always Free database, run as a backup-only user from a scheduled job. Its grants may differ from Oracle Free's.
2. The copy to Object Storage with `DBMS_CLOUD.PUT_OBJECT`, and the restore from it. Ideally through a resource principal, so no stored secret is needed.
3. Step 4: whether Data Pump can encrypt and compress its files there.
4. Times and sizes there, and a restore into the second Always Free database or the local container.
5. How many backups to keep. Files in `DATA_PUMP_DIR` count against the database's 20 GB, so the job deletes its copy after uploading.
6. The outside check that the newest backup is recent.
