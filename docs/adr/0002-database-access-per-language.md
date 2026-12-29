# ADR 0002: Database access per language

**Status:** Accepted (2026-12-11). Proposed 2026-12-10. Separate runtime users were decided beforehand, then tested on both targets. **Revised 2026-12-13** (proposed and accepted the same day): password limits for service users (#88). **Revised 2026-12-17** (proposed and accepted the same day): node-oracledb run as a service (#44). **Revised 2026-12-19** (proposed 2026-12-18, accepted 2026-12-19): the `oracledb` crate run as a service, and its pool (#12). **Revised 2026-12-19 by ADR 0022:** the Rust crate's pin moves to `=26.0.0-beta.7`. **Revised 2026-12-22** (proposed 2026-12-20, accepted 2026-12-22): python-oracledb run as a service, through its asyncio API (#201). **Revised 2026-12-23** (proposed 2026-12-22, accepted 2026-12-23): a service's runtime user gets object grants on the tables it uses, never a schema privilege, which also reaches the schema's migration history (#224). Keycloak is the exception (ADR 0004). **Revised 2026-12-28** (proposed and accepted the same day): the asyncio API's first test over TLS runs against namuroh-dev before the lottery's release, not after its first merge (#201).
**Spike:** S1. Results in `spikes/s1/README.md`.

## Context

Services in several languages each own one schema on the same database. Each needs a driver that is light, runs in Docker on arm64, needs no Oracle client library (Instant Client), and works locally and against Always Free over TLS (ADR 0001).

## Decision

**One schema per service, with two database users per service:**

- **The owner** (`svc_x`) holds the tables. It gets only `CREATE SESSION`, `CREATE TABLE`, `CREATE SEQUENCE`, `CREATE VIEW` and a quota on the data tablespace: no `ANY` privileges, no roles, and no grants on other schemas. Only the migration runner signs in as the owner (ADR 0003).
- **The runtime user** (`svc_x_app`) is what the service signs in as. It owns nothing and has only `CREATE SESSION`. The owner grants it what the service uses, table by table, as object grants (`grant select, insert on notes to svc_x_app`), in the schema's own folder: in the migration that creates a table, or the one after. It cannot create, change or drop any table, and it can't reach a table it has no grant on, the schema's migration history (`SCHEMA_MIGRATIONS`) included (revision 2026-12-23, #224).
  - **Not a schema privilege** (`... ANY TABLE ON SCHEMA svc_x`), as first decided: the migration history is a table in the same schema, so the running service could rewrite which migrations ran, such as recording a migration it hasn't run, whose text is public, so that the runner skips it; and every table added later would be reachable with no decision. ADR 0020's revision of 2026-12-18 made the first object grant (pages' writes); quake watch was the first service with object grants alone (ADR 0022); whoami and pages moved over with `svc_whoami/004`–`008` and `svc_pages/005`–`006` (#224).
  - **Keycloak keeps its schema privileges** (ADR 0004, revision 2026-12-23): it creates and changes its own tables at each upgrade, so its runtime user's grants can't be written as migrations.
- Services name their tables through the owner's schema (`svc_x.items`), which they take from configuration.

**Password limits** (revision 2026-12-13). Every service user's profile (ADR 0010's `svc_owner` and `svc_app_N`) sets, besides its session cap:
- **`PASSWORD_LIFE_TIME UNLIMITED`.** Passwords don't expire. Otherwise a profile inherits `DEFAULT`'s limits, which on Autonomous Database expire a password after 360 days, with 30 days' grace. Nobody is prompted when a service's password expires: the grace period only raises a warning a driver may not surface, and then sign-ins fail and the service answers 503. Rotation runs from a runbook instead, on a schedule and whenever a password may have leaked (ADR 0013).
- **`PASSWORD_ROLLOVER_TIME 1`.** After a change, the old password keeps working for a day beside the new one, so a rotation needs no downtime: change it, deploy the new one, and the old one stops working on its own.
- **`FAILED_LOGIN_ATTEMPTS UNLIMITED`.** Failed sign-ins never lock the account. Autonomous Database's `DEFAULT` locks it for a day after 10, so one deploy with a wrong password would take the service down for a day. Guessing is already impractical: the database accepts connections only from its allow list (ADR 0001), the passwords are long and random, and Oracle delays each failed sign-in by about a second.

Services don't retry a sign-in that waiting won't fix: a wrong password (`ORA-01017`), a locked account (`ORA-28000`) or an expired password (`ORA-28001`).

**Drivers:**

| Language | Driver | Notes |
|---|---|---|
| Go | go-ora v2 (v2.9.0), through `database/sql` | Pure Go. Use `BuildJDBC` with the descriptor, and set its `SSL` option when the descriptor says `tcps`. `BuildJDBC` can't read an easy-connect string (`host:port/service`), which is one more reason every environment uses a full descriptor |
| Rust | Oracle's `oracledb` crate, pinned exactly (`=26.0.0-beta.7`; revision 2026-12-19, ADR 0022) | Pure Rust; TLS through rustls with its own root certificates; no OpenSSL. Published by Oracle (the 0.9.x versions are an unrelated older crate). Fallback: `oracle-rs`. Its API is blocking: a service calls it on its runtime's blocking threads (tokio's `spawn_blocking`). Its pool (26.0.0-beta.6, and 26.0.0-beta.7) has no idle timeout and no wait timeout (ADR 0010). Ran as a service against Oracle Free in the quakes spike (2026-12-18): filtered reads, a 500-row `MERGE` in one round trip (`execute_batch`, with null magnitudes and places among the rows), deletes, and `INSERT … RETURNING … INTO` |
| Python | python-oracledb, thin mode (26.2.0) | Used by the migration runner and the S0 check. Run as a service through its asyncio API in the Python service spike (2026-12-20, Oracle Free; revision 2026-12-22, #201): `create_pool_async`, every call awaited, with filtered reads, an insert with `RETURNING … INTO` and its commit, at the cap under load. Over TLS, **the sync API** reaches Autonomous Database at every deploy, from the same base image and version: the migration runner. **The asyncio API's** TLS is unproven: it may take another path through the driver (not checked). Its first test is a short script, run by hand against namuroh-dev over TLS before the PR that releases the lottery: every merge to `main` deploys (ADR 0011), so a test after it would make production the first (revision 2026-12-28, #201) |
| TypeScript | node-oracledb, thin mode (26.1.0) | Connected to Always Free and ran queries in the DRCP spike; ran as a service against Oracle Free in the TypeScript service spike (conformance suite, 2026-12-17). Bind variables can't be named `:uid`, which Oracle reserves (`ORA-01745`) |

**Shared conventions:**
- Every component takes one `DB_DSN`, a full connect descriptor: plain TCP to the local container, TLS to the cloud.
- Each service's pool opens connections on demand and closes them after 60 s idle. Its maximum and its runtime user's profile cap are the same number, from ADR 0010's budget (default 2).

## Evidence

Measured on both targets: the local container (arm64) and Always Free over TLS from the Mac.

| Check | Local | Cloud |
|---|---|---|
| Insert and read back, Go and Rust, as the runtime user | Pass | Pass |
| The owner grants the schema privilege itself, with no extra privilege | Pass | Pass |
| Runtime user reading the other service's table | Refused, ORA-00942 | Refused, ORA-00942 |
| Runtime user creating a table in its own service's schema | Refused, ORA-01031 | Refused, ORA-01031 |
| A table created after the grant: runtime user inserts and selects, no new grant | Pass | Pass |
| Runtime user dropping that table | Refused, ORA-01031 | Refused, ORA-01031 |
| 200 sequential roundtrips per service | 0 failures | 0 failures; median 37 ms (Go), 39 ms (Rust) |
| Database sessions after the burst | 1 per service | 1 per service |

**Password limits** (whoami's database tests, #88, on Oracle Free 23.26.4, 2026-12-13):

| Check | Result |
|---|---|
| Old and new password right after `ALTER USER ... IDENTIFIED BY` | Both sign in |
| 12 failed sign-ins, then the right password | Signs in; each failed sign-in took about 1 s |
| A wrong password, from whoami's pool | `ORA-01017`, not retried |

Not yet tested on Autonomous Database. Its docs give the `DEFAULT` limits above and say rollover is supported for application schemas; the post-merge TLS check on namuroh-dev should confirm both.

**Object grants** (#224, Oracle Free 23.26.4, 2026-12-22; revision 2026-12-23):

| Check | Result |
|---|---|
| The owner revokes the schema privilege it granted | Pass, with no extra privilege |
| A revoke of a privilege no longer held | `ORA-25709`; a revoke naming several fails whole if any is gone, revoking none |
| The runtime user on its schema's migration history, with no grant on it | Read, insert, update and delete all refused, `ORA-00942` |
| On its table, a privilege it wasn't granted | Refused, `ORA-41900` |
| An insert into an identity column, with `RETURNING`, through `INSERT` alone | Pass: no sequence grant |
| The schema owner reading the schema privileges granted on its schema | Not possible: `USER_SCHEMA_PRIVS` lists those granted to it, `DBA_SCHEMA_PRIVS` needs a DBA |

The S1 table above stays as measured; its "A table created after the grant" row describes the schema privilege this revision replaces.

Sizes and memory:

| | Image (uncompressed) | Memory |
|---|---|---|
| svc-go (distroless static) | 32.7 MB | RSS about 5.6 MiB after the cloud burst |
| svc-rust (distroless cc) | 59.3 MB | RSS about 0.4 MiB; its whole address space is about 6 MB |

The low Rust figure was checked against RSS, as S1 asked. It is real, not an artifact of how `docker stats` counts.

## Consequences

- No service needs Instant Client or OpenSSL, so images stay small and need no Oracle downloads.
- **The Rust driver is a beta, so it is pinned exactly.** Betas may break things between releases, and without `=` any `cargo update` would pull a new beta in as a side effect. Each new release comes as its own PR from Dependabot (ADR 0016, issue #72): CI runs the database tests against the local container, `namuroh-dev` gets the TLS check after the merge, and a break is rolled back by reverting that PR. If a release can't be fixed forward, try `oracle-rs` before Instant Client.
- **26.0.0-beta.7** (2026-12-17) is the first update for #72. It removes `Config::set_user()`, `set_password()` and `set_new_password()` for `set_credentials()`, replaces chrono with jiff, and makes timestamp constructors return `Result`; its pool's settings are the same as beta.6's. The quakes spike's code uses none of the removed calls.
- Isolation is enforced by the database, not by convention: a service's credentials cannot read another service's tables.
- A bug or a leaked credential in a running service can damage rows, but not drop or reshape tables.
- **A new table needs its grant,** in its schema's folder, with what the service does to it (revision 2026-12-23, #224). A service using a table it has no grant on fails its own database tests, and whoami's, pages' and quake watch's also check their runtime user's grants as a list, so a grant beyond it fails them too.
- Identity columns need no sequence grant.
- Runtime users add no sessions; owners connect only while migrations run.
- A Python service uses the asyncio API alone (ADR 0008, "Python as a server"), so no handler blocks the event loop on a round trip (revision 2026-12-22, #201).

## Alternative considered: the service signs in as the owner

This is simpler: one credential per service, and table names need no schema prefix. It is also what software needs if it changes its own schema at startup, such as an ORM's auto-migration. Rejected: owner rights let a running service drop or alter its tables, and nothing in namuroh's design needs DDL at runtime.

**Keycloak is not an exception** (S2, ADR 0004). By default it applies its own schema changes when it starts, which needs owner rights. With `migration-strategy=validate` it runs as a runtime user instead. One run as the owner creates the schema, and changes it on each Keycloak upgrade.

## Open

- **The Rust driver's pool.** S1 used one connection; the DRCP spike then used the crate's pool against Always Free (minimum 0, maximum the cap). Its idle timeout is untested (issue #12). *Done (revision 2026-12-19, #12):* measured in the quakes spike; see ADR 0010.
