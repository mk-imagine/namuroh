# ADR 0010: The connection budget

**Status:** Proposed (2026-12-10), awaiting review
**Spikes:** S1, S2 and S5. S5's session checks are in `spikes/s5/README.md`.

## Context

An Always Free database allows 30 sessions at once (plan, "Facts checked on 2026-12-07"; its `sessions` parameter is 30). Every service, Keycloak, the migration runner, the nightly backup, admin tools and Oracle's own jobs share them. The gateway keeps its state in Redis (ADR 0006), so it takes none.

Measured so far:
- **S1:** each service held 1 session through 200 sequential round trips, with its pool capped at 2 (ADR 0002).
- **S2:** Keycloak held 3–5 sessions with its pool at 1/1/5, never above 5, even with 100 sign-ins at once (ADR 0004).
- **S5:** the nightly backup takes 3 sessions for about 85 s (ADR 0009). S5 also checked what the limit counts, what happens at it, and whether the database can cap one user.

## Decision

**The budget.** Each row gets a share of the 30, and every user that can be capped gets a cap matching its share:

| Who | Sessions | Database user, and its cap |
|---|---|---|
| Oracle's own jobs | 2 | Reserved. They run as SYS, which is Oracle's to manage. S5 saw one at a time |
| The nightly backup, or an in-place restore | 3 | Reserved: the scheduler's session and Data Pump's master and worker. A profile doesn't count Data Pump's sessions. `db_backup` itself: 1, for its own sign-ins |
| The migration runner | 1 | One run at a time (ADR 0003), one connection at a time: ADMIN for the admin folder, then each owner. Each owner (`svc_x`): 1 |
| ADMIN (console tools, the runner's admin folder, restores) and the keep-alive | 2 | `keepalive`: 1. ADMIN can't be capped, so this row is by agreement |
| Keycloak | 5 | `svc_keycloak_app` and `svc_keycloak`: 5 each. Keycloak's upgrade runs as the owner while the runtime Keycloak is stopped, so they never hold 5 each at once |
| Services | 16 | Each runtime user (`svc_x_app`): 2. At 2 each, that is room for 8 services |
| Spare | 1 | |
| **Total** | **30** | |

**Caps are enforced by the database, not only by each pool.**
- Each user is created with a profile whose `SESSIONS_PER_USER` is its cap, in the admin folder's migration that creates it (ADR 0003). The profiles are created there first: for example `svc_app` (2), `svc_owner` (1), `svc_keycloak` (5) and `one_session` (1, for `db_backup` and `keepalive`).
- A service whose pool is set too high gets `ORA-02391` on its extra sessions, instead of taking sessions that Keycloak or the backup needs.
- Without caps, one misconfigured pool can fill the database. A full database drops new connections without an Oracle error, and a backup due then starts about 10 minutes late, unrecorded (Evidence).
- Two rows can't be enforced: Oracle's own jobs and the backup's Data Pump sessions. They are reserved instead, which is why every cap that can be set is set.

**Pools match the caps.**

| Component | Pool | Setting |
|---|---|---|
| Go (go-ora through `database/sql`) | at most 2, 1 kept idle | `SetMaxOpenConns(2)`, `SetMaxIdleConns(1)` |
| Python (python-oracledb) | 1 to 2 | `create_pool(min=1, max=2, increment=1)`, waiting for a free connection when both are busy |
| TypeScript (node-oracledb) | 1 to 2 | `poolMin: 1`, `poolMax: 2` |
| Rust (the `oracledb` crate) | 1 to 2 | Its pool type is untested (ADR 0002) |
| Keycloak | 1/1/5 | `KC_DB_POOL_*` (ADR 0004) |

- At about 1 ms per query inside the region (ADR 0001), one connection serves hundreds of queries a second, so 2 is enough for this platform's traffic. A request that finds both busy waits; it doesn't open a third.
- One idle connection per service avoids the 60 ms of a new connection on the first request after a quiet period.

**Deploys stop a service before starting its new version** (Docker Compose's default), one service at a time. With a cap of 2, a new version started beside the old one would be refused once the old one holds both. Each deploy costs a few seconds of downtime per service.

## Evidence

S5, on namuroh-dev (Always Free, 26ai), 2026-12-10, from the Mac:

| Check | Result |
|---|---|
| The limit | 30 sessions. The 31st connection was closed by the database: python-oracledb reports `DPY-4011: the database or network closed the connection`, with no Oracle error |
| What counts | Every user session: client connections, a scheduler job's session, Data Pump's master and worker, and Oracle's own scheduler jobs (one, as SYS, seen during the backup and while the database was full) |
| The nightly job's sessions | 3 more than before, for 84 s: the scheduler job, Data Pump's master and its worker |
| An export job due while the database is full | It didn't start, and nothing recorded it: still `SCHEDULED`, no run, no failure. Once sessions were free, it started about 10.5 minutes after it was due and succeeded. The same job with sessions free started at once |
| A per-user cap (`SESSIONS_PER_USER 2` in a profile; `resource_limit` is `TRUE`) | 2 sessions, then `ORA-02391: exceeded simultaneous SESSIONS_PER_USER limit` |
| `db_backup` capped at 2, then 1 | The export job succeeded both times, with Data Pump's 2 sessions under `db_backup`: profiles count sign-ins, not Data Pump's sessions |

## Consequences

- **8 services at most, at 2 sessions each.** A ninth needs a smaller pool for some services, or a second database. The second Always Free slot is the restore-drill database (ADR 0009), so a second production database would take it.
- **Adding a service means adding its users with their profiles** in the admin folder. The budget table is the place to check that the total stays at 30.
- **A full database is quiet.** New connections are dropped without an Oracle error, and a backup due then starts late, unrecorded. The outside check that the newest backup is recent (ADR 0009) catches a backup that never runs, not one that is 10 minutes late.
- **Deploys aren't zero-downtime.** A few seconds per service per deploy.
- **ADMIN is the one user with no cap.** Its row holds by agreement only: one console tool or one restore at a time, and no restore while the nightly job runs.

## Open for Phase 1

- **The Rust driver's pool** (ADR 0002) and node-oracledb's, with their caps.
- **Zero-downtime deploys,** if wanted: the new version would need room beside the old, such as a cap of twice the pool during the deploy, or a pool of 1 with a cap of 2.
- **Database Actions and other console tools:** whether they take sessions from the 30. Untested.
- **An alert before the database fills,** for example the keep-alive reporting the session count.
- **A ninth service:** smaller pools for quiet services, or a second database.
- **A backup that starts with only 1 or 2 sessions free:** whether Data Pump fails or waits. S5's check stopped before the delayed job retried with 2 free.
