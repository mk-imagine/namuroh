# Spike: the migration runner's lock and one-statement files (#17, #14)

> **Archived.** This spike's code is under the tag `archive/spike-migrations` (`git checkout archive/spike-migrations`), and isn't reused in v2. The steps below, and check 8's script, need that checkout.

**Status:** Run 2026-12-12, on Oracle Free and on `namuroh-dev`. Every pass/fail check passed on both, with the same results. Check 8 (a DDL check for CI) was added after, and run on Oracle Free only.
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

All on the Mac, in Docker; nothing was installed on the host. The two databases ran in parallel.

1. **Oracle Free:** `gvenzl/oracle-free:23.26.4-slim-faststart@sha256:cebd977833411a42170777d8e9ccf616a028a2bb137ae96498354ab6c7510268` on a private Docker network, ready in about 15 s, with a generated SYSTEM password in a gitignored env file.
2. **The probe**, `probe.py`: python-oracledb 26.2.0 in thin mode, in `python:3.14-slim-trixie@sha256:38252129834048ebaf378a26f982717f92dc6328708291e8638eb3d9c5940e58`. As the admin user, it creates a scratch user `SPIKE_MIG`, runs checks 1 to 6 with separate connections for each session, and drops the user at the end. Check 3a kills a holder process with SIGKILL.
3. **`namuroh-dev`:** the same probe, as ADMIN, with S1's gitignored `spikes/s1/.env.cloud` passed through `--env-file`.
4. **The follow-up**, `followup.py` (check 7), on both databases: whether the server or the driver accepts a trailing `;`, and the full error text for SQL*Plus's `/`.
5. **Cleanup:** `SPIKE_MIG` dropped on both (the scripts check it); the Oracle Free container, its network and the env file deleted. Results are in `out/` (gitignored).

## Results

The same on both databases: Oracle AI Database 26ai Free 23.26.4.0.0, and Autonomous Database 23.26.4.1.0.

| Check | Oracle Free (SYSTEM) | `namuroh-dev` (ADMIN) |
|---|---|---|
| 1. The admin user takes the lock | Pass, through a role: SYSTEM has no direct grant, and `EXECUTE_CATALOG_ROLE` has one | Pass: ADMIN has a direct grant, with grant option |
| 2. The lock survives commits | Pass: after the holder's DDL and commit and an owner's DDL, a second session's request timed out (result 1, 2.0 s); after the release it succeeded at once | Pass, the same (1.7 s) |
| 3a. Holder's process killed (SIGKILL) | Pass: the waiting request succeeded at once (0.0 s) | Pass (0.01 s) |
| 3b. Holder disconnects without releasing | Pass, at once | Pass, at once |
| 4. Two statements in one call (two `CREATE`s on one line, the same as a file, `CREATE` then `INSERT`) | All refused with `ORA-03405: End of query reached; no additional text should follow.` No table left behind | The same |
| 5. One statement ending in `;` (alone, with a newline, after comments ending in `;`) | Accepted | Accepted |
| 5. No terminator | Accepted | Accepted |
| 5. PL/SQL block, and `CREATE PROCEDURE`, as written with `END;` | Accepted; the procedure `VALID` | The same |
| 5. PL/SQL block followed by SQL*Plus's `/` | Refused: `ORA-06550` with `PLS-00103: Encountered the symbol "/"` | The same |
| 6. PL/SQL block whose second `EXECUTE IMMEDIATE` DDL fails | Refused with `ORA-00955`, and the first table stayed: partly applied | The same |
| 7. `EXECUTE IMMEDIATE` of a `CREATE` ending in `;` (no driver involved) | Accepted | Accepted |
| 7. `EXECUTE IMMEDIATE` of two `CREATE`s | Refused with `ORA-03405`; no table | The same |
| 7. `;` then a comment line; a space before `;`; `;;` | All accepted | All accepted |

## Findings

1. **`DBMS_LOCK` works as #17's run lock, in both places, with no extra grant.** It survives the commits DDL makes, and it is released at once when the holder's process dies or disconnects. So no fallback lock is needed.
2. **SYSTEM's access comes through a role.** That works in the runner's anonymous blocks, but wouldn't inside a stored procedure with definer's rights. ADMIN's grant is direct.
3. **The server enforces one statement per call.** Two statements are refused while parsing, with nothing applied, also through `EXECUTE IMMEDIATE`, where no driver is involved. So it holds for any driver or language, and #14 needs no separate check for SQL files: a two-statement file fails CI's fresh run with nothing applied.
4. **The server accepts a trailing `;`.** Files can be sent unchanged, with no splitting and no stripping, which also removes ADR 0003's problem 8. The one form refused is SQL*Plus's `/` line.
5. **A PL/SQL block is one statement to the server, but its DDL commits one by one.** A block with two DDL statements whose second fails stays partly applied, and nothing in the database prevents it.

## What it means for the runner

Proposals, for #17, #14 and the runner (#83) to decide:

- **#17:** the runner's admin session allocates the lock `NAMUROH_MIGRATE` and requests it with `release_on_commit => FALSE` before applying anything, and keeps it for the whole run. A second run waits a short time, then stops with a clear message.
- **#14:** each file is sent to Oracle whole, as one statement. A file with two statements fails at once with nothing applied. PL/SQL blocks are allowed where needed, but one holding more than one DDL statement is caught only in review.
- **The admin folder:** each service's `CREATE USER` and grants are several statements, so they become one file each.

## Not tested

- **A holder whose connection is lost without being closed** (a network cut or a VM losing power, rather than a crash). The server then holds the lock until it notices the dead connection. The runner's message on timeout should say how to find and end the old session.
- **What `ALLOCATE_UNIQUE` does besides.** Oracle's documentation, not reread for this spike, says it commits the caller's transaction and keeps the name in `SYS.DBMS_LOCK_ALLOCATED` until it expires, renewed by each call. The runner allocates before applying anything, so neither should matter; check both when building it.
- **Another driver.** Finding 3 comes from the server, but only python-oracledb ran the checks.

## Check 8: counting each file's DDL in CI

Finding 5 leaves a gap Oracle can't close: a PL/SQL block with more than one DDL statement. A text scan would miss DDL run in a loop, built from strings, or inside a procedure the block calls. So this check counts what runs instead. It's meant for CI's database only; production never gets the trigger.

**How it works** (`ddltrigger.py`, run on Oracle Free 23.26.4 as SYSTEM):
- `BEFORE DDL ON DATABASE` and `AFTER DDL ON DATABASE` triggers log each event with the session's SID, the event, the object and the statement text (`ora_sql_txt`). Oracle masks passwords in that text (`IDENTIFIED BY *`).
- For each case, run in one session, the script pairs each `AFTER` with the latest open `BEFORE` of the same statement, and drops a `BEFORE` that is never closed (a failed DDL, or an `IF NOT EXISTS` with nothing to do). It then counts the pairs not nested inside another pair.

**What took three tries:**
1. **A plain count of `AFTER` events** overcounts. A primary key or unique column logs its implicit indexes, `CREATE USER` logs an internal `GRANT INHERIT PRIVILEGES … TO PUBLIC`, and `DROP USER … CASCADE` logs every object it drops.
2. **Counting distinct statement texts** fails the same way, because Oracle's own statements have their own text.
3. **A nesting depth kept in a package variable** got every case right, but a `BEFORE` without its `AFTER` leaves the depth raised, which would hide the DDL after it in the same block. Pairing the logged events fixes that: the last run's two extra cases (c24, c25) were built to break the counter, and they count correctly.

**Results of the last run:** every case counted as wanted, except the JavaScript module.

| Case | Top-level DDL counted |
|---|---|
| One statement each: `CREATE TABLE` (also with a primary key and unique column, an identity column, or CLOB and JSON columns), `CREATE INDEX`, `ALTER TABLE` (a column, a primary key), `COMMENT`, `CREATE VIEW`, `CREATE SEQUENCE`, `CREATE PROCEDURE`, `GRANT`, `TRUNCATE`, `DROP TABLE` | 1 each |
| Admin statements: `CREATE USER` with a quota, a two-privilege `GRANT`, a schema-privilege `GRANT`, `ALTER USER`, `DROP USER … CASCADE` (20 nested drops) | 1 each |
| `CREATE TABLE IF NOT EXISTS` with the table already there; a failing `CREATE TABLE` | 0 |
| A block: one DDL then DML through `EXECUTE IMMEDIATE` | 1 |
| A block: two DDL; one `EXECUTE IMMEDIATE` looped 3 times; a call to a procedure that runs two DDL; `CREATE USER` then `GRANT` | 2, 3, 2, 2 |
| A block whose second DDL fails | 1 (the first, which stayed) |
| A block: `IF NOT EXISTS` with nothing to do, then two DDL; a failing DDL caught by an exception handler, then two DDL (one with a primary key) | 2, 2 |
| `CREATE MLE MODULE` | Not tested: this image refuses it (`ORA-00439: feature not enabled: MLE`) |

**What it means:** in CI, before applying migrations, the runner installs the two triggers as the admin user. After each file, it reads that session's events, and fails the PR if the file ran more than one top-level DDL statement.

**Limits:**
- It sees only the path CI ran. A block with an `IF` could take another branch in production.
- JavaScript modules are untested.
- Each DDL statement in CI writes two log rows, which is negligible.

