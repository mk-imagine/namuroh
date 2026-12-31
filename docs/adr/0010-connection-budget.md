# ADR 0010: The connection budget

**Status:** Accepted (2026-12-11). Proposed the same day. **Revised 2026-12-13** (proposed and accepted the same day): CI checks the budget (#61); Go's pool and retry are built and tested (#12, #62). **Revised 2026-12-15** (proposed and accepted the same day): `one_session` for `keepalive`, and the keep-alive's retries (#90). **Revised 2026-12-16** (proposed and accepted the same day): the alert before the sessions run out (#64). **Revised again 2026-12-16** (proposed and accepted the same day): Go's errors when the database is full (#62). **Revised 2026-12-17** (proposed and accepted the same day): Python's and Node's pools measured, and Phase 2's budget (#193). **Revised 2026-12-19** (proposed 2026-12-18, accepted 2026-12-19): Rust's pool measured, with its job, and an idle reaper (#12). **Revised 2026-12-19 by ADR 0022:** quake watch built at its planned 3 sessions, and measured in the service with its job. **Revised 2026-12-22** (proposed 2026-12-20, accepted 2026-12-22): Python's asyncio pool measured as a service, and a Python service with a job holds a second pool for it (#201). **Revised 2026-12-22 by ADR 0025:** the lottery calculator's planned 3 sessions, in two pools; with its first slice, the services built cap at 10 of 12. **Revised 2026-12-31 by ADR 0025** (accepted 2027-01-01): two pools under one user, measured (#201).
**Spikes:** S1, S2, S5, the DRCP spike, the pool-sessions spike, the quakes spike and the Python service spike. S5's session checks are in `spikes/s5/README.md`, the DRCP spike in `spikes/drcp/README.md`, the pool-sessions spike in `spikes/pool-sessions/README.md`, the quakes spike in `spikes/quakes/README.md`, the Python service spike in `spikes/py-service/README.md`.

## Context

An Always Free database allows 30 sessions at once (plan, "Facts checked on 2026-12-07"; its `sessions` parameter is 30). Every service, Keycloak, the migration runner, the nightly backup, admin tools and Oracle's own jobs share them. The gateway keeps its state in Redis (ADR 0006), so it takes none.

Measured so far:
- **S1:** each service held 1 session through 200 sequential round trips (ADR 0002).
- **S2:** Keycloak held 3–5 sessions with its pool at 1/1/5, never above 5, even with 100 sign-ins at once (ADR 0004).
- **S5:**
  - the nightly backup takes 3 sessions for about 85 s (ADR 0009);
  - the limit counts every session, and a full database fails quietly;
  - a profile can cap each user's sessions.
- **The DRCP spike:** Oracle's server-side pool, which this ADR rejects (below).
- **The pool-sessions spike** (#193): python-oracledb's and node-oracledb's pools close idle sessions on their own once an idle timeout is set, 1 to 2 times the timeout after the last use; Python's default timeout (0) never closes them.

Decided: the goal is sessions allocated on demand, not a way around the 30. Sessions fall into four kinds:
- **time and function critical:** Keycloak;
- **function critical only:** the backup, which can wait;
- **time critical only:** services;
- **spares.**

## Decision

**The 30 sessions:**

| Kind | Who | Sessions | How |
|---|---|---|---|
| Time and function critical | Keycloak | **5, pinned** | Its pool holds all 5 at all times (`KC_DB_POOL_INITIAL_SIZE`, `KC_DB_POOL_MIN_SIZE` and `KC_DB_POOL_MAX_SIZE` all 5), so nothing else can take them. Its users' profiles cap them at 5 |
| Emergency access | ADMIN | **1, kept free** | By the budget: the services' caps leave it free |
| Oracle's own jobs | SYS | **2, kept free** | By the budget. S5 saw one at a time |
| Time critical only | Services | **22, shared on demand** | Each service's pool opens connections when a request needs one and closes them after 60 s idle. Its runtime user's profile caps it at its pool's maximum. **The services' caps add up to 22 or less.** Default cap: 2 |
| Function critical only | The backup, migrations, the keep-alive, restores | **Borrowed** | From the part of the 22 that services aren't using; they wait when there isn't enough |
| Spares | | | Whatever part of the 22 is unused at the moment |

- **On demand, not reserved.** A quiet service holds no sessions, so its share is free for the backup and migrations. A busy service waits in its own pool once it reaches its cap, without taking another service's share.
- **Why the caps add up to 22 or less.** A profile caps one user; nothing caps a group of users. If the services' caps added up to more, a surge could take ADMIN's and Oracle's seats. Keycloak would still be safe, since it holds its 5.
- **Caps are enforced by the database, not only by each pool.** Each user is created with a profile whose `SESSIONS_PER_USER` is its cap, in the admin folder's migration that creates it (ADR 0003). A pool set higher than its cap gets `ORA-02391` on its extra sessions, instead of taking others' sessions. Profiles: one per service cap in use (for example `svc_app_2`), `svc_owner` (1), `svc_keycloak` (5) and `one_session` (1, for `keepalive`). `db_backup` has its own profile.

**CI checks the budget** (revision 2026-12-13, #61). After applying the migrations to Oracle Free, CI reads every user's profile from the database, so a later `ALTER PROFILE` or `ALTER USER` counts too. It fails when the services' caps (profiles `svc_app_N`) add up to more than 22, when a `svc_app_N` profile doesn't cap at N, or when a user the migrations created has no capped profile from the list above (`DEFAULT` allows unlimited sessions). `tools/migrate/session_budget.py`, run by `apply-check.sh`.

**Operations borrow and wait:**
- **The backup** runs at the quietest hour. It starts only when at least 6 sessions are free: its 3, plus the 3 kept free for ADMIN and Oracle. Otherwise it tries again 15 minutes later. If no backup has succeeded for about 6 hours past its time, the outside freshness check alerts (ADR 0009). A surge of half an hour only delays it.
- Its 3 sessions (the scheduler's, and Data Pump's master and worker) can't be capped by a profile, which is why the job checks first rather than relying on a cap.
- **Migrations** (1 session, at deploy) and **the keep-alive** (1, a second a day) retry when refused. The keep-alive retries for about 7 minutes, except on `ORA-01017`, `ORA-28000`, `ORA-28001` or `ORA-01045` (revision 2026-12-15, #90).
- **Restores** (ADMIN, with Data Pump's 2) run when the database is quiet.

**A refused connection means "wait and retry".** At 30 the database drops a new connection without an Oracle error (`DPY-4011`). Every pool retries with backoff for a few seconds, and a service then answers 503.

**Pools:**

| Component | Pool | Settings |
|---|---|---|
| Go (go-ora through `database/sql`) | 0 to its cap, idle connections closed after 60 s | `SetMaxOpenConns(cap)`, `SetMaxIdleConns(cap)`, `SetConnMaxIdleTime(60 * time.Second)` |
| Python (python-oracledb) | 0 to its cap, idle connections closed after 60 s | `create_pool(min=0, max=cap, increment=1, timeout=60, getmode=oracledb.POOL_GETMODE_TIMEDWAIT, wait_timeout=…)`, or `create_pool_async(…)` with the same settings in a service (revision 2026-12-22, #201). `timeout` must be set: its default, 0, keeps every session. **A service with a job holds two pools,** as the same user: the requests' (`max` the cap less one) and the job's (`max` 1). Their maximums add up to the cap, so requests never take the job's session, and the job never waits behind requests |
| TypeScript (node-oracledb) | 0 to its cap, idle connections closed after 60 s | `poolMin: 0`, `poolMax: cap`, `poolIncrement: 1`, `poolTimeout: 60`, `queueTimeout: 5000` (a full pool answers 503 after 5 s) |
| Rust (the `oracledb` crate) | 0 to its cap; **the whole pool closed after 60 s with nothing in use** | `set_min_connections(0)`, `set_max_connections(cap)`, `set_connection_increment(1)`. The crate has no idle timeout, so the service closes the pool itself once nothing has used it for 60 s, and opens a new one on the next call. A semaphore in front of `acquire()` holds the cap less one for requests and one for the job; a request waits for a permit at most 5 s, then gets 503, so `acquire()` never blocks on a full pool |
| Keycloak | 5, pinned | 5/5/5 (`KC_DB_POOL_*`) |

- At about 1 ms per query inside the region (ADR 0001), one connection serves hundreds of queries a second, so a cap of 2 fits most services.
- The first request after a quiet minute pays for a new connection, about 60 ms inside the region (ADR 0001).
- **A pool's maximum is its cap, exactly.** Set above it, requests past the cap fail with `ORA-02391` instead of waiting, in either driver (#193).
- **A quiet pool's sessions close 1 to 2 times its idle timeout after its last request** (110–115 s at 60 s): each pool sweeps once per timeout.
- **Rust's pool holds every session it opened until it closes** (#12): the crate (26.0.0-beta.6 and beta.7) has a minimum, a maximum and an increment, and no idle timeout. Without a reaper, a Rust service holds its peak sessions for good, as Python's did with `timeout=0`. With the reaper, a quiet service holds none: its sessions closed 69 s after the last request, and again 69 s after the next one. Unlike the other drivers' per-connection timeouts, the reaper closes the pool only when nothing is in use: a service that sees a request every few seconds keeps its peak until a quiet minute. The cap still bounds it.
- **Python's asyncio pool behaves as its sync pool does** (revision 2026-12-22, #201). At the cap under load it held the cap, and it handed idle sessions back 62–78 s after the last request (timeout 60 s). Waiters were served in turn. The second pool for a job, like Rust's permits, keeps one session for the job. The pool's own `wait_timeout` already bounds each part's wait, so it needs no permits. Two pools under one user hold the cap together (revision 2026-12-31, ADR 0025): in the lottery's database test, for 30 s, with 8 readers on its request pool, and its job's 15 runs and the rules' refresh on the other, the user held 3 sessions at most, its cap, and nothing was refused. A reader waited and read in 3.8 ms at the median, 4.1 ms at the 95th percentile (64,156 reads).
- **A refused connection fails requests already waiting in the pool,** not only the one that opened it. Each service retries around the pool's acquire: Python `ORA-02391`, `DPY-4011`, `DPY-6005`/`DPY-6000`; Node `ORA-02391`, `NJS-500`/`NJS-521`, `NJS-511`/`ORA-12523`.

**Deploys stop a service before starting its new version** (Docker Compose's default), one service at a time.

**DRCP isn't used.** Oracle's server-side pool is on in Always Free, but the DRCP spike rejected it:
- **Its benefit reaches only some languages.** Over DRCP, Rust's and Go's idle pools hand their sessions back between requests; Python's and Node's keep theirs, even with implicit pooling. With dedicated sessions, all four hand idle sessions back after their idle timeout (#193; Rust's through the service's reaper, #12), so DRCP adds nothing for them.
- **It rests on undocumented behavior.** Pooled sessions aren't counted against the 30, but they share an undocumented ceiling of about 59 with dedicated sessions.
- **That ceiling fails badly.** At it, the database refused every dedicated sign-in for about 2 minutes and closed a session that was already open.
- **ADMIN can't configure it,** and its listed maximum (40) wasn't enforced.

It could be revisited for Rust services alone.

## Evidence

**S5,** on namuroh-dev (Always Free, 26ai), 2026-12-10, from the Mac:

| Check | Result |
|---|---|
| The limit | 30 sessions. The 31st connection was closed by the database: python-oracledb reports `DPY-4011: the database or network closed the connection`, with no Oracle error |
| What counts | Every user session: client connections, a scheduler job's session, Data Pump's master and worker, and Oracle's own scheduler jobs (one, as SYS, seen during the backup and while the database was full) |
| The nightly job's sessions | 3 more than before, for 84 s: the scheduler job, Data Pump's master and its worker |
| An export job due while the database is full | It didn't start, and nothing recorded it: still `SCHEDULED`, no run, no failure. Once sessions were free, it started about 10.5 minutes after it was due and succeeded. The same job with sessions free started at once |
| A per-user cap (`SESSIONS_PER_USER 2` in a profile; `resource_limit` is `TRUE`) | 2 sessions, then `ORA-02391: exceeded simultaneous SESSIONS_PER_USER limit` |
| `db_backup` capped at 2, then 1 | The export job succeeded both times, with Data Pump's 2 sessions under `db_backup`: profiles count sign-ins, not Data Pump's sessions |


**The DRCP spike,** on namuroh-dev from the Mac, 2026-12-11 (details in its README):

| Check | Result |
|---|---|
| Pooled sessions and the 30 | 60 pooled requests ran at once beside dedicated sessions; 25 busy pooled sessions sat beside a full 30 dedicated, with every session working |
| The shared ceiling | With 40 pooled sessions cached, the 20th dedicated sign-in was refused and an open session was closed. With 60 cached, every dedicated sign-in was refused for about 2 minutes |
| A profile's cap on pooled sessions | Refused at once past the cap (`ORA-02391`), not queued |
| Drivers' idle pools | Rust and Go hold no sessions; python-oracledb and node-oracledb hold theirs, even with `POOL_BOUNDARY` |
| Cost from the Mac | A query on a held connection 8 ms; over DRCP 8–16 ms; a new dedicated connection 138 ms; a new DRCP connection 94 ms |

**Go's pool and retry** (whoami's database tests, #12, #62, 2026-12-13, Oracle Free, runtime user on profile `svc_app_2`):

| Check | Result |
|---|---|
| Sessions before any request | 0 |
| The pool full (2 connections held) | 2 sessions; a third request waited, and got through as soon as one was freed |
| A request past its time with the pool full | Refused, answered 503 |
| Idle sessions, with the idle time set to 2 s | All closed |
| A second pool taking the profile's 2 sessions | go-ora: `ORA-02391`, retried with backoff, then given up and answered 503; a session freed during the retries let the request through |
| A wrong password | `ORA-01017`, not retried (ADR 0002) |
| The database full (Oracle Free, PDB `sessions` lowered, the rest filled by the admin user) | go-ora: `read: connection reset by peer` (`*net.OpError`), then `ORA-12523` from the listener on each later attempt; retried, then answered 503; a session freed during the retries let the request through, and a new connection succeeded about 40 ms after a session was freed |

**The pool-sessions spike** (#193, 2026-12-17, Oracle Free, python-oracledb 26.2.0 and node-oracledb 26.1.0, thin, runtime user capped at 2 by a profile):

| Check | Result |
|---|---|
| Sessions before any request (`min` 0) | 0, both drivers |
| 8 workers on a pool at the cap | Peak 2; all served, queued |
| Idle, with the idle timeout at 60 s | 0 after 110 s (Node) and 115 s (Python) |
| Idle, with Python's default `timeout` (0), or Node's `poolTimeout: 0` | 2, kept |
| `min` 1 | 1 kept |
| The pool's maximum 4 over a cap of 2 | 6 of 24 served, 18 `ORA-02391`, in either driver and Python's either wait mode |
| The PDB full, 1 session free | 2 of 8 served; the rest refused (Python `DPY-4011`, `DPY-6005`; Node `NJS-500`, `NJS-511`/`ORA-12523`); all served once sessions were freed |

**Rust's pool** (the quakes spike, #12, 2026-12-18, Oracle Free, `oracledb` 26.0.0-beta.6, the runtime user capped at 3 by a profile, 8 readers with no pause; counted in `v$session` as the pool-sessions spike counted):

| Run | Load | Idle | One request, then idle |
|---|---|---|---|
| The job every 10 s writing 500 rows, beside the readers; reaper 60 s | peak 3, the cap (2 requests, 1 job); 31,663 requests in 60 s, all 200, p50 14.0 ms, p95 26.1 ms; 19 writes, none overlapping | 3: the job keeps the pool in use | 3 |
| The job every 15 minutes; reaper 60 s | peak 2; 47,170 in 60 s, all 200, p50 9.4 ms, p95 17.0 ms | 2, then 0 at 69 s | 35.2 ms, opening a new pool; 1, then 0 at 69 s |
| The crate alone (reaper off) | peak 2; 27,543 in 30 s, all 200 | 2 for 120 s, never fell | 2.6 ms; 2 for 120 s |

**Python's asyncio pool** (the Python service spike, #201, 2026-12-20, Oracle Free, python-oracledb 26.2.0, the runtime user capped at 3 by `svc_app_3`; counted in `v$session` as the pool-sessions spike counted). The pool: `min=0, max=3, increment=1, timeout=60`, TIMEDWAIT with a 5 s wait.

| Pool | Load (8 workers, 30 s) | Idle after the load | One request after 150 s idle |
|---|---|---|---|
| `create_pool`, run 2 | peak 3 | 3, then 0 at 68 s | about 230 ms, opening a session; 1, then 0 at 65 s |
| `create_pool_async`, run 1 | peak 3 | 3, then 0 at 68 s | about 230 ms; 1, then 0 at 62 s |
| `create_pool_async`, run 2 | peak 3 | 3, then 0 at 78 s | 1, then 0 at 65 s |

The pools alone, with no HTTP: 8 callers for 20 s at the cap of 3, each taking a session, making a 20 ms call and handing it back.

| Pool | Calls | Timeouts | Wait for a session, p50 / p95 / max | Calls per caller |
|---|---|---|---|---|
| `create_pool`, 8 threads | 2,783 | 0 | 41.7 / 43.4 / 235 ms | 345–349 |
| `create_pool_async`, 8 tasks | 2,829 | 0 | 41.8 / 42.6 / 121 ms | 353–354 |

*Not run:* the retry when the database is full. The helper package retries `ORA-02391`, `DPY-4011`, `DPY-6005` and `DPY-6000`, as #193 measured them, and the listener's refusals (`ORA-12516`, `ORA-12519`, `ORA-12520`, `ORA-12523`), for about 3 s, then answers 503.

## Consequences

- **Phase 2's services cap at 12 of 22** (#193): whoami 2, pages 2, quake watch 3, the lottery calculator 3, accounts 2; a service with a scheduled job takes one more for it (`svc_app_3`): quake watch's 3 are 2 for requests and 1 for its job, and it measured a peak of 3 with the job writing beside 8 readers, never past the cap, with no request refused (#12). The service itself, built, peaked at 3 in each of four runs (revision 2026-12-19, ADR 0022). With everything at once (Keycloak, every service at its cap, the backup, a migration and the keep-alive) the database peaks at 25 of 30. Room for 5 more services at a cap of 2. A quiet service costs no sessions. The lottery calculator's 3 are 2 for requests and 1 for its jobs, in two pools (revision 2026-12-22, #201). With its first slice, the services built cap at 10 of Phase 2's planned 12 (revision 2026-12-22, ADR 0025).
- **Keycloak always holds 5 sessions,** even when nobody is signing in. That is the price of its guarantee.
- **ADMIN's and Oracle's seats hold by the budget, not by the database.** Someone has to keep the services' caps at 22 or less. Overcommitting them would make sharing between services more dynamic, at the cost of those two seats.
- **A full database is quiet.** New connections are dropped without an Oracle error, and a job due then starts late, unrecorded. Pools retry, the backup checks for room first, and the outside freshness check (ADR 0009) catches a backup that never runs.
- **Deploys aren't zero-downtime:** a few seconds per service per deploy.

## Open for Phase 1

- **The backup's check for room:** `db_backup` needs to read the session count (a grant on `v$session`), and the job needs its retry loop.
- **A CI check that the services' caps add up to 22 or less,** read from the admin folder's profiles. *Done (revision 2026-12-13):* read from the database after the migrations are applied (#61).
- **The Rust crate's idle timeout,** and each language's pool tested against its profile cap. *Go's is done (revision 2026-12-13):* #12. *Python's and Node's are done (revision 2026-12-17):* #193. *Rust's is done (revision 2026-12-19, #12):* the crate has no idle timeout; a reaper in the service closes the idle pool. An idle timeout in the crate itself is the correct fix, asked for upstream in `oracle/rust-oracledb#72` ("Support pool idle timeout and maximum connection lifetime", open since 2026-11-06); the reaper goes when it lands. A wait timeout for `acquire()` is `oracle/rust-oracledb#118` ("Pool::acquire() blocks with no time limit when the pool is at max_connections", filed 2026-12-19); the semaphore in front of `acquire()` goes when it lands.
- **The retry on a refused connection** in each language: which error each driver raises, and for how long to retry. *Go's is done (revision 2026-12-13, 2026-12-16):* `ORA-02391` at the cap, retried for 3 s (#62). When all sessions are taken, go-ora gets no Oracle error: the database resets the connection (`read: connection reset by peer`), and the listener then answers `ORA-12523` until a session is free. Both are retried the same way, and tested on Oracle Free with the PDB's `sessions` lowered.
- **Database Actions and other console tools:** whether they take sessions from the 30. Untested.
- **An alert before the database fills.** *Done (revision 2026-12-16):* Oracle's `Sessions` metric, alarmed above 24 of 30 for 10 minutes, fewer than the backup's 6 free, with an absence alarm (#64). Whether it counts Oracle's own sessions is checked in production.
- **Overlapping deploys:** an idle old version holds nothing, so old and new might share the cap with retries. Untested.
