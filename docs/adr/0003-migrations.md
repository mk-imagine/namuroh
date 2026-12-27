# ADR 0003: Migrations

**Status:** Accepted (2026-12-11). Proposed 2026-12-10. **Revised 2026-12-12** (proposed and accepted the same day): one run at a time (#17), and one statement per file with CI's DDL check (#14), from the migrations spike. **Revised 2026-12-14** (proposed and accepted the same day): an open question from rollback (#93). **Revised 2026-12-23** (proposed 2026-12-22, accepted 2026-12-23): a schema folder grants its runtime user object grants, table by table, not a schema privilege; and a file that revokes is safe to apply again (#224).
**Spikes:** S1. The runner was `spikes/s1/migrate/`, now under the tag `archive/spike-s1`. The migrations spike tested the run lock and one-statement files. Results in `spikes/migrations/README.md`; its code is under the tag `archive/spike-migrations`.

## Context

Each service owns a schema (ADR 0002), and its tables change over time. The tool that applies those changes must work locally and on Always Free. The plan rules out Java tools such as Flyway and Liquibase, and prefers v1's Python runner, generalized.

## Decision

A small Python runner (python-oracledb, thin mode), run in Docker:

- **One folder per schema, applied as that schema's owner,** so a migration can change only its own schema.
- **An admin folder** runs as SYSTEM locally and ADMIN in the cloud. It creates each service's owner and runtime user with their minimal grants (ADR 0002), in one file per statement (see below). Every service shares it, and one history records it, so its files share one numbering across services: S2's Keycloak users are `004` and `005`, after S1's `001`–`003`.
- **Each service folder's migrations** create its tables and grant the runtime user what it uses on each, as object grants (ADR 0002, revision 2026-12-23, #224): in the migration that creates the table, or the one after. Never in the admin folder, which runs before the schema folders, so on a fresh database the table doesn't exist yet. The schema's dump carries the owner's grants.
- **Tracking:** applied files are recorded in a `SCHEMA_MIGRATIONS` table in each schema, with a SHA-256 of each file. Applied files are skipped. An applied file whose contents changed is an error.
- **Forward only.** There are no down migrations; a fix is a new file.
- **A file applies cleanly a second time** wherever the runner may apply it again (revision 2026-12-23, #224): after a run stopped between a file's statement and its record, and after a restore in place from an older dump, which brings back that schema's older history (ADR 0009), so the next run applies the later files again. A `CREATE` or `GRANT` already does. A `REVOKE` of a privilege no longer held fails (`ORA-25709`), so a revoke is a block that treats that error, and only that one, as done, one privilege a file: a revoke naming several fails whole when any is gone, revoking none (`svc_whoami/005`–`008`, `svc_pages/006`).
- **Placeholders:** `{{NAME}}` is filled from the environment variable `MIG_NAME`. Passwords and per-environment values stay out of the SQL files, such as the tablespace (`USERS` locally, `DATA` in the cloud). The checksum covers the unfilled text.
- **One statement per file, sent whole** (#14). The runner sends each file to Oracle unchanged, as a single statement: no splitting, and a trailing `;` stays. Oracle refuses a second statement in the same call while parsing it (`ORA-03405`), before anything runs, so a file with two statements fails CI's run on a fresh database with nothing applied. This matters because Oracle commits each DDL statement at once: a file that failed halfway would stay partly applied and unrecorded. SQL*Plus's `/` line is refused, so files don't use it.
- **A PL/SQL block holds at most one DDL statement.** A block is one statement to Oracle, but each DDL inside it commits on its own, so a block whose second DDL fails stays partly applied. Blocks are for procedures and for logic around a single change. Oracle can't enforce this rule, so CI does: before applying migrations, the runner installs `BEFORE` and `AFTER DDL ON DATABASE` triggers in CI's database that log each DDL event. After each file, it pairs those events, leaves out Oracle's own nested DDL (implicit indexes, a cascade's drops), and fails the PR if the file ran more than one top-level DDL statement. Production's database never gets the triggers.
- **One run at a time** (#17). Before applying anything, the runner's admin session allocates the user lock `NAMUROH_MIGRATE` (`DBMS_LOCK`) and requests it with `release_on_commit => FALSE`, keeping it for the whole run. DDL commits don't release it, and it ends with the session, so a crashed run frees it. A second run waits a short time, then stops with a message naming the lock and how to find and end the session holding it.

**A deploy step applies migrations,** before new service versions start (decided 2026-12-11). Only the deploy step holds the owners' and ADMIN's passwords; running services hold neither, nor any right to change a schema.

Phase 1 rebuilds the runner from this design; the spike code is not carried over.

## Evidence

- Locally: applied per schema, a rerun skipped everything, and an edited applied file was refused.
- In the cloud: applied as ADMIN, then as each owner, into tablespace `DATA`, in about 3 seconds. A rerun skipped everything.
- On both: the runtime-user files, added later as `002`, applied on top of `001` while `001` was skipped.
- **The run lock** (migrations spike, on Oracle Free and Autonomous Database 23.26.4): SYSTEM (through a role) and ADMIN (a direct grant) took the lock with no extra grant. After the holder's DDL and commits, a second session's request timed out; after the release, it succeeded at once. When the holder's process was killed, or it disconnected without releasing, a waiting request succeeded at once.
- **One statement per call** (the same spike, on both databases): two `CREATE`s, or a `CREATE` then an `INSERT`, in one call were refused with `ORA-03405`, leaving no table, also through `EXECUTE IMMEDIATE`, where no driver is involved. One statement ending in `;` was accepted, with or without a newline, comments, a space before it, or `;;`; PL/SQL blocks and `CREATE PROCEDURE` ran as written. A block whose second `EXECUTE IMMEDIATE` DDL failed left the first applied.
- **CI's DDL check** (the same spike, check 8, on Oracle Free): the paired `BEFORE` and `AFTER` events counted one top-level statement for each single DDL tried, internal and nested DDL included, and the true count for blocks with two DDL statements, a loop, a procedure call, a caught error, or an `IF NOT EXISTS` with nothing to do. A plain count of events overcounts: implicit indexes, `CREATE USER`'s internal grant and a cascade's drops log events of their own.

## Consequences

- No JVM, and one small tool every language shares. The runner image (302 MB, Python slim) is only used for running migrations, never by a running service.
- Each schema's history lives in its own schema, so a Data Pump backup of a schema (S5) carries its migration history with it.
- Running the admin folder needs the ADMIN password, so only the deploy step holds it.

## Where this will cause friction

Most likely first. The fixes are proposals for Phase 1.

1. **Parallel branches.** Always-on agents will open migration PRs in parallel. Two branches can each add a `003_…` file, or one can merge a file that sorts before one already applied. The runner applies any unapplied file in name order without noticing, so environments can end up applying the same files in different orders. *Fix:* the runner refuses an unapplied file that sorts before the newest applied one. CI refuses a PR whose new files don't sort after everything on `main`, so the later branch renumbers when it rebases.
2. **Edits to deployed files go unnoticed until deploy.** The checksum check only fires where a file was already applied. CI starts from a fresh database, so a PR that edits an old migration passes CI and fails in production. *Fix:* a CI check that migration files already on `main` are unchanged.
3. **Two runs at once.** Two deploys, or a deploy and a manual run, can apply the same file twice. The second fails partway, because DDL commits immediately. A table lock wouldn't help, since each DDL statement's commit releases it. *Fix:* one runner at a time, through a deploy queue or a database lock that survives commits. *Decided (revision 2026-12-12):* the `DBMS_LOCK` user lock above.
4. **The runner holds every owner's password, plus ADMIN's.** With runtime users, owners exist only for migrations. *Fix to test:* make owners schema-only accounts (no password) and let one migrator user sign in through them (proxy authentication). That leaves one secret instead of one per service.
5. **Restoring a schema (S5).** A dump brings back each schema's user, password, grants (the object grants on its tables included, and Keycloak's schema privileges; revision 2026-12-23, #224), quota and own migration history (ADR 0009). What it lacks is what the admin folder makes outside those schemas: the profiles, `db_backup`, and ADMIN's record of the admin folder, which lives in ADMIN's schema. After such a restore, the runner would apply the admin folder again and fail at its first `create user`. *Fix (decided 2026-12-15, ADR 0009, #52):* a restore into a fresh database runs the admin folder first, with `migrate apply --admin-only`, then imports.
6. **Rolling back a service.** Forward-only means older code must keep working against the newer schema. Renames and drops take two releases: add the new form, move the code over, then remove the old form.
7. **Keycloak manages its own schema** through its own Liquibase, in one run as its owner per Keycloak upgrade (ADR 0004). Its schema sits outside this runner, apart from the admin folder creating its users and the grant to its runtime user. *To try:* `migration-strategy=manual` writes the SQL to a file, which this runner could apply.
8. **Statement splitting.** A statement ends at a line ending in `;`. PL/SQL is recognized only by a block's first line (`BEGIN`, `DECLARE`, `CREATE … PROCEDURE|FUNCTION|PACKAGE|TRIGGER|TYPE`). JavaScript modules (`CREATE MLE MODULE`) would be cut at their first `;`, as would a statement with a comment line ending in `;`. Rare while namuroh avoids PL/SQL. *Decided (revision 2026-12-12):* files are sent whole, with no splitting.
9. **Deleted or renamed files** that were already applied aren't reported. *Fix:* the runner lists recorded files missing from disk.

## Open, for Phase 1

- **Whether each migration must work with the release before it** (revision 2026-12-14, proposed; #93). A rollback redeploys the release before without running migrations (ADR 0011), so the older code runs on the newer schema. Additive migrations allow that; a dropped or renamed column doesn't, and needs a fix that moves forward instead. A rule such as expand-then-contract (add first, remove only in a later release) would make every rollback safe, at the cost of two releases for each removal. Until then, a rollback names the migrations the older release lacks and stops unless told to accept them (ADR 0011).

- Whether CI's DDL check counts JavaScript modules (`CREATE MLE MODULE`) correctly: the Oracle Free image refused them (`ORA-00439: feature not enabled: MLE`). The check sees only the path CI ran, so a block with an `IF` could still do more in production.
