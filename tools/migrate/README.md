# migrate

The migration runner (ADR 0003). It applies `migrations/`: the `_admin` folder as the admin user (SYSTEM locally, ADMIN in the cloud), then each schema folder as that schema's owner, in name order. It runs in Docker as a deploy step, never inside a service.

## Commands

```sh
docker build --build-context migrations=migrations -t namuroh-migrate tools/migrate
docker run --rm --env-file <env file> -v "$PWD/migrations:/migrations:ro" namuroh-migrate plan /migrations
docker run --rm --env-file <env file> -v "$PWD/migrations:/migrations:ro" namuroh-migrate apply /migrations
```

- **The migrations are in the image,** at `/migrations`, from the build context `migrations` (`--build-context migrations=migrations`), so production runs the ones its release was built from (#92). Mounting a folder at `/migrations`, as above and in the local stack, takes their place.
- `plan` checks everything and lists the files it would apply. `apply` checks everything, then applies.
- `ahead` prints each migration the database has recorded that this tree doesn't have, as `folder/file`, one a line, and nothing when the schema isn't ahead. Before a rollback, the deployer asks the older release's runner: those are the changes the older code will run against (ADR 0011).
- `keycloak-version` (no folder) prints the Keycloak version its schema records, from Keycloak's own `MIGRATION_MODEL` table, or `none` for an empty schema. The deployer asks before an owner run, since an upgrade backs up the schema first (ADR 0004). `KEYCLOAK_SCHEMA` names the schema, `svc_keycloak` by default.
- `pre-upgrade-backup` (no folder) backs up Keycloak's schema and its runtime user before an upgrade's owner run (ADR 0004, #206), and checks the backup. It makes a one-off scheduler job owned by `db_backup` that runs the nightly's procedure (`_admin/033`) with the two users, the folder `pre-upgrade/` of `MIG_BACKUP_BUCKET_URI` (or `DATA_PUMP_DIR`, with `none`), a name `keycloak-<schema's version>-<time>`, and no retries. It waits for the job's `backup_log` row, up to `--wait` seconds (600 by default), then checks the outcome, the fingerprint (Keycloak's schema and users alone), Data Pump's log (completed, every table the fingerprint names), and with a bucket, what's in it, read back through the resource principal. Exit 1, saying why, on any failure: no schema yet, the run lock taken, too few free sessions, the wait run out, or a check failed. The deployer runs it; `deploy/README.md`, "Upgrading Keycloak".
- Every check runs before anything is applied:
  - file and folder names;
  - each schema's history: an applied file that changed, a recorded file missing from disk (#19), or an unapplied file sorting before the newest applied one (#15);
  - the variables each pending file needs, and each existing owner's password;
  - before any SQL, each `MIG_<NAME>_PASSWORD`, given as a file or not (#242): printable ASCII but `"` and `'`, at most 1024 bytes. A password goes into a migration's text as it is, inside `identified by "…"` or, for the dump password, 019's `'…'`, so the runner refuses any other, naming its variable and file, never its value. ADMIN's password only signs in, so it isn't checked. Why each character is refused: `password_problem` in `rules.py`.
- A run holds the Oracle user lock `NAMUROH_MIGRATE` from start to end (#17). A second run waits `--lock-timeout` seconds (30 by default), then stops, naming the session that holds the lock.
- Each file goes to Oracle whole, as one statement (#14). A file of DML is committed together with its record.
- `--admin-only` plans or applies the admin folder alone. It's the first step of a restore into a fresh database (ADR 0009, #52): it makes what a dump doesn't carry (the profiles, `db_backup`, ADMIN's record of the admin folder) before the import brings back the schemas, each with its own record.
- **The dump password** (ADR 0009, #169): once the admin folder has given `db_backup.backup_secret` its version column (029), every `apply`, `--admin-only` too, stores `MIG_BACKUP_DUMP_PASSWORD` with `MIG_BACKUP_DUMP_VERSION`, Vault's version number, as a new row when the newest row's version differs, after the files, and prints `stored the dump password, version <n>, for the backup job`. So a rotation is a new Vault version, then a deploy, and a fresh database gets the current version too. `plan` lists it as `pending the dump password, version <n>`. A run with nothing to apply and nothing to store prints `nothing to apply`.
- `--count-ddl` is for CI's database only. It installs DDL triggers for the run, and fails a file that ran more than one top-level DDL statement. Production's database never gets them.

**Exit codes:** 0 done; 1 a check or a file failed; 2 bad usage; 3 another run holds the lock.

## Environment

| Variable | What it holds |
|---|---|
| `DB_DSN` | A full connect descriptor: plain TCP to the local container, TLS to the cloud (ADR 0001) |
| `ADMIN_USER`, `ADMIN_PASSWORD` | The admin user: `system` locally, `ADMIN` in the cloud |
| `ADMIN_PASSWORD_FILE`, `MIG_<NAME>_FILE` | Instead of `ADMIN_PASSWORD` or a `MIG_<NAME>`: a file holding the value, as production and the local stack hand secrets over (ADR 0013). Setting both is an error |
| `MIG_<SCHEMA>_PASSWORD` | Each schema owner's password, such as `MIG_SVC_WHOAMI_PASSWORD` for `svc_whoami` |
| `MIG_<NAME>` | The value of each `{{NAME}}` placeholder, such as `MIG_DATA_TS` (`USERS` locally, `DATA` in the cloud) |
| `MIG_BACKUP_DUMP_PASSWORD`, `MIG_BACKUP_DUMP_VERSION` | The dump password, Vault's `db-backup-dump`, and its version number. The second is needed with the first, and both once `db_backup.backup_secret` has its version column; checked before anything is applied. Locally the version is `1` |
| `TNS_ADMIN`, `DB_WALLET_PASSWORD` | Only for mutual TLS with a wallet, ADR 0001's fallback |

The admin folder creates each owner with the placeholder `{{<SCHEMA>_PASSWORD}}`, so one variable serves both the `CREATE USER` and the runner's sign-in. The runner never prints a file's filled text.

## Writing a migration

- **Names:** `migrations/<schema>/NNN_words.sql`: three digits, then lowercase words. A new file sorts after every file already on `main` in its folder; CI checks that.
- **One statement per file.** A trailing `;` is fine. SQL*Plus's `/` line isn't accepted. Two statements fail, with nothing applied.
- **A PL/SQL block holds at most one DDL statement.** Each DDL inside a block commits on its own, so CI's `--count-ddl` run fails a block that runs two.
- **Forward only.** Never edit, delete or rename a file on `main`; CI fails that (#16). A fix is a new file.

## Tests and CI

CI's `migrate` job (`.github/workflows/ci.yaml`) runs on every PR that touches `migrations/`, `tools/migrate/`, `compose.yaml` or `tools/stack.sh`: `check_changes.py`, `test.sh` and `apply-check.sh`. Each runs the same on the Mac, on namurim, and in CI.

```sh
tools/migrate/test.sh            # all tests, against a throwaway Oracle Free
tools/migrate/test.sh -k lock    # extra arguments go to pytest
tools/migrate/apply-check.sh     # the repository's migrations, as CI applies them
```

`test.sh` builds the test image, starts the local stack's `db` (`compose.yaml`) as a Compose project of its own, runs pytest against it, and removes everything. It needs only Docker, and its project name is unique to each run, so runs in parallel don't collide. Most of the tests are the runner's own, on made-up schemas. `tests/test_lottery_schema.py` is the lottery's: its rules are entered by hand, so the database checks each row, and this applies the repository's `svc_lottery` and shows that each constraint takes a right row and refuses each kind of wrong one by its name (ADR 0025). It then recomputes each version, the tax tables and the sales models from the rows entered, against the figures their sources print (odds, shares of sales, taxes), so a typing slip fails. Last, it applies the files that give the runtime user `read` in place of `select` one at a time, then all again: every table must stay readable after each, `read` alone at the end, and the second time clean (ADR 0003). A new constraint there needs its wrong rows in that file, and a new version its printed figures, or a test fails.

`apply-check.sh` runs the local stack's `db` and `migrate` from empty, the same way: everything applied with `--count-ddl`, then once more to show nothing is left. `tools/stack.sh` gives each secret in `compose.yaml` a random value, as a file. A schema's password reaches the runner only through `compose.yaml`'s `migrate` service, as `MIG_<SCHEMA>_PASSWORD_FILE` with its secret in the service's `secrets` and the file's top-level `secrets`, so a schema folder not wired there fails this check with `set MIG_<SCHEMA>_PASSWORD`. `MIGRATIONS`, an absolute path, tries another tree. Last, `restore_check.py` remakes the database as a fresh one and restores a backup into it as ADR 0009 says (the admin folder first, then the import), then checks the copy against the backup's fingerprint and that a full run finds nothing to apply.

`session_budget.py` is ADR 0010's budget check (#61), run by `apply-check.sh` after the migrations are applied. It reads each user's profile from the database and fails when the services' caps (profiles `svc_app_N`) add up to more than 22, when a `svc_app_N` profile doesn't cap at N, or when a user has no capped profile from ADR 0010.

`backup_check.py` is the nightly backup's check (ADR 0009, #94), also run by `apply-check.sh`: the job's schedule, `db_backup` with no password, the dump password stored with its version (#169), a real export of every `SVC_` schema (unencrypted, so naming no password version), and the waits for the run lock and for free sessions. Then the pre-upgrade backup, through the runner, on a stand-in Keycloak schema: nothing to back up before it exists; Keycloak's schema and users alone, with their own fingerprint; at once failures, with no retry, for the run lock and free sessions; a wait that runs out; and an upgrade rolled back by restoring it in place (#206). Oracle Free has no Object Storage, encryption or compression, so `backup_check_adb.py` checks those on Autonomous Database, by hand, against namuroh-dev (never production); its docstring has the command. One run as the job runs, then: the dump under `nightly/`, and under `monthly/` only as the month's first; no local copies left; compressed and encrypted; unreadable without the dump password and readable with it; its password's version in `<name>.version` beside it and in `backup_log` (#169); and the database unable to overwrite or delete a backup (#49).

`check_changes.py` is CI's check of a branch against `main` (#15, #16). It needs only Python's standard library and git, with `main`'s history: `python3 tools/migrate/check_changes.py --base origin/main`.

## Dependencies

`requirements.txt` and `requirements-dev.txt` are pinned with hashes, generated from the `.in` files:

```sh
docker run --rm -v "$PWD/tools/migrate:/w" -w /w python:3.14-slim-trixie sh -c 'pip install -q pip-tools &&
  pip-compile -q --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url -o requirements.txt requirements.in &&
  pip-compile -q --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url -o requirements-dev.txt requirements-dev.in'
```
