# Spike: the migration runner's lock and one-statement files (#17, #14)

**Status:** Planned 2026-12-12; not run yet.
**Issues:** #17 (one run at a time) and #14 (one DDL statement per file), for the runner (#83). The runner's other rules (#15, #16, #19) are plain logic and need no spike.

## The questions

ADR 0003's runner applies each schema's files as that schema's owner, and the admin folder as SYSTEM locally and ADMIN in the cloud. Oracle commits every DDL statement at once, which shapes two of its rules:

- **#17: one run at a time.** Two deploys, or a deploy and a manual run, could apply the same file twice. A table lock doesn't help: each DDL statement's commit releases it. The proposal: the runner's admin session takes an Oracle user lock through `DBMS_LOCK.REQUEST`, with `release_on_commit => FALSE`, and holds it for the whole run. A second run waits a short time, then refuses.
- **#14: one DDL statement per file.** A file that fails halfway stays partly applied and unrecorded. The proposal: the runner sends each file to Oracle as one statement. Oracle should then refuse a file holding two statements while parsing it, before running anything, so CI's run on a fresh database fails that PR with nothing applied, and no separate check is needed. It also does away with S1's statement splitting at lines ending in `;`, which can cut a JavaScript module or a commented line (ADR 0003, problem 8). Its cost falls on the admin folder: each service's `CREATE USER` and grants, several DDL statements, become one file each, or one PL/SQL block (check 6).

What this spike checks, on Oracle Free (the local and CI database) and on `namuroh-dev` (Autonomous Database 26ai, as in production):

1. **The admin user can take the lock:** SYSTEM on Oracle Free and ADMIN on Autonomous Database can call `DBMS_LOCK.ALLOCATE_UNIQUE` and `DBMS_LOCK.REQUEST` without an extra grant. If ADMIN can't, whether it can grant itself `EXECUTE` on `DBMS_LOCK`.
2. **The lock survives commits:** while session A holds it, A runs DDL (an implicit commit), and another session runs DDL as a schema owner. A second admin session's request still times out (result 1). After A releases it, the request succeeds (result 0).
3. **The lock ends with its session:** if session A disconnects without releasing it, as a crashed runner would, a waiting request then succeeds.
4. **Two statements in one call fail before anything runs:** `CREATE TABLE a …; CREATE TABLE b …` sent in one `execute` raises an error, and neither table exists afterward. The same for DDL followed by DML.
5. **What one statement looks like:** whether a single SQL statement with a trailing `;` is refused (so the runner must strip it), and whether a PL/SQL block, which needs its `END;`, runs as sent.
6. **The PL/SQL gap:** a block running two DDL statements through `EXECUTE IMMEDIATE`, the second one failing, leaves the first applied. Expected; recorded so #14 can decide how to treat such blocks.

## Pass

- **1 to 3 pass on both databases:** #17 uses `DBMS_LOCK`. If ADMIN can't use it on Autonomous Database, the fallback is tested the same way: a dedicated connection that holds a row lock (`SELECT … FOR UPDATE`) on a table in the admin schema and never commits.
- **4 passes on both:** #14 needs no separate check for SQL files; CI's fresh run catches a two-statement file with nothing applied. 5 sets the runner's rule for terminators, and 6 what #14 says about PL/SQL blocks.

## Steps

All on the Mac, in Docker; nothing is installed on the host.

1. **Oracle Free:** start `gvenzl/oracle-free:23.26.4-slim-faststart` (the image Phase 0 used, pinned by digest at the run) on a private Docker network, and wait for it to be ready.
2. **The probe:** a throwaway Python script (python-oracledb in thin mode, version pinned) in a `python:3.14-slim-trixie` container on the same network. As SYSTEM, it creates a scratch user `spike_mig` that can create tables, then runs checks 1 to 6, using separate connections for sessions A and B and for the owner.
3. **`namuroh-dev`:** the same probe, as ADMIN, using S1's gitignored `spikes/s1/.env.cloud` (`ADMIN_USER`, `ADMIN_PASSWORD`, `DB_DSN`). The Mac's address must still be on the database's access list. The password is passed to the container through the env file, never printed.
4. **Cleanup:** drop `spike_mig` on both databases, release every lock, and stop and remove the Oracle Free container and its network.

## Results

Not run yet.
