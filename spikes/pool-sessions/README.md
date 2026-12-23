# Spike: what Python's and Node's pools hold (#193)

> **Archived.** This spike's code is under the tag `archive/spike-pool-sessions` (`git checkout archive/spike-pool-sessions`), and isn't reused in v2; its measurements stay in `results/`. The Run steps below need that checkout.

**Status (2026-12-17):** done, on Oracle Free. Phase 2 plan, Stage 0.

**Question:** ADR 0010 says Python's and Node's pools keep idle sessions, where Rust's and Go's hand them back (from the DRCP spike). Is that so with the ADR's own pool settings, and do Phase 2's services fit in the 30?

**Short answer:**
- **Both pools hand idle sessions back, once an idle timeout is set,** with no request needed to trigger it. python-oracledb's `timeout` defaults to 0 (never), so its pool keeps every session it opened. node-oracledb's `poolTimeout` defaults to 60 s, and its pool hands them back. The DRCP spike idled only 30 s, with Python's default, so it saw both keep them.
- **A session closes between 1 and 2 times the timeout after its last use:** the pools sweep once per timeout. With 60 s: 110–115 s; with 20 s: 30–40 s.
- **`min` is held for good.** With `min=1` (`poolMin: 1`), 1 session stays open, from the pool's start.
- **A pool's maximum must equal its user's cap.** Set above it, the pool doesn't queue: requests past the cap fail with `ORA-02391`, 18 of 24 in the test, even in Python's `WAIT` mode.
- **A refused connection fails waiting requests too.** With the PDB full, a pool holding 1 session failed 6 of 8 requests (`DPY-4011` or `DPY-6005`/`ORA-12523` from Python; `NJS-500`/`NJS-521` or `NJS-511`/`ORA-12523` from Node), instead of queuing them for its open session. Retries, as ADR 0010 already requires, cover it.
- **Phase 2 fits:** the services' caps add up to 12 of 22, and the whole database peaks at 25 of 30.

## Run

Needs only Docker:

```sh
./run.sh   # about 35 minutes; results in results/*.jsonl
```

`run.sh` starts the spike's own Oracle Free (`compose.yaml`, the same image as the stack's), creates the throwaway users, runs each driver's experiments side by side, then the full-database and DRCP checks one at a time, and deletes everything. `IDLE` (default 180) sets the idle phase in seconds.

## Method

- **The database:** Oracle Free, `gvenzl/oracle-free:23.26.4-slim-faststart` pinned by digest, as `compose.yaml` at the root runs it. `resource_limit` is `TRUE`.
- **The users:** `pool_py` and `pool_node`, each on a profile `pool_cap_2` (`SESSIONS_PER_USER 2`), as a service's runtime user is on `svc_app_2`. Each has `CREATE SESSION` only.
- **The count:** a separate connection as `SYSTEM`, reading `select count(*) from v$session where username = :u`, every 0.2 s during load and every 5 s while idle. The pool's own count (`pool.opened`, `pool.connectionsOpen`) is recorded beside it.
- **Each experiment:** create the pool; wait 2 s (start); 8 workers, 3 rounds each, taking a connection, querying, holding it 1 s and handing it back (load: 4 times the cap); 180 s untouched (idle); one acquire and release; 60 s more; close.
- **The full database:** the PDB's `sessions` set 6 above those open, `SYSTEM` sessions taking all but one, then a pool at the cap under 4 workers; then the `SYSTEM` sessions closed and the load again. ADR 0010's stand-in for the cloud's 30, as whoami's tests do.
- **DRCP:** started in the root as `SYS` (`dbms_connection_pool.start_pool`), then each driver's pool over `(server=pooled)` with connection class `SPIKE`, at a maximum of 4 against the cap of 2.

**Pinned:**

| What | Version |
|---|---|
| Oracle Free | `gvenzl/oracle-free:23.26.4-slim-faststart@sha256:cebd977833411a42170777d8e9ccf616a028a2bb137ae96498354ab6c7510268` |
| Python | `python:3.15-slim-trixie@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d` (3.15.3), the migration runner's |
| python-oracledb | 26.2.0, thin, hashes from `tools/migrate/requirements.txt` |
| Node | `node:24-bookworm-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8` (24.24.0) |
| node-oracledb | 26.1.0, thin (its default), locked in `node/package-lock.json` |

## Results

Oracle Free in Docker, locally, 2026-12-17. Cap 2 throughout. Idle: when the sessions fell, counted from the last request; samples every 5 s.

**python-oracledb** (`create_pool`):

| Settings | Start | Load (8 workers) | Idle 180 s | After one more request, then 60 s |
|---|---|---|---|---|
| `min=0, max=2, increment=1` (`timeout` default, 0) | 0 | peak 2; 24 of 24 served, queued | 2, never fell | 2, then 2 |
| `min=0, max=2, increment=1, timeout=60` (ADR 0010's) | 0 | peak 2; 24 of 24 | 2, then 0 at 115 s | 1, then 0 |
| `min=0, max=2, increment=1, timeout=20` | 0 | peak 2; 24 of 24 | 2, then 0 at 35 s | 1, then 0 |
| `min=1, max=2, increment=1, timeout=20` | 1 | peak 2; 24 of 24 | 2, then 1 at 35 s | 1, then 1 |
| `max=4` over the cap, `getmode=TIMEDWAIT, wait_timeout=5000, timeout=20` | 0 | peak 2; 6 served, 18 `ORA-02391` | 2, then 0 at 40 s | 1, then 0 |
| `max=4` over the cap, `getmode=WAIT` (default), `timeout=20` | 0 | peak 2; 6 served, 18 `ORA-02391` | 2, then 0 at 40 s | 1, then 0 |
| The PDB full, 1 session free; `max=2, timeout=20, TIMEDWAIT` | — | peak 1; 2 of 8 served; 1 `DPY-4011`, 5 `DPY-6005` (`DPY-6000`, like `ORA-12523`) | | |
| The same, the PDB's sessions then freed | — | peak 2; 8 of 8 | 2, then 0 at 40 s | |

**node-oracledb** (`createPool`):

| Settings | Start | Load (8 workers) | Idle 180 s | After one more request, then 60 s |
|---|---|---|---|---|
| `poolMin: 0, poolMax: 2, poolIncrement: 1, poolTimeout: 0` | 0 | peak 2; 24 of 24, queued | 2, never fell | 2, then 2 |
| `poolMin: 0, poolMax: 2, poolIncrement: 1` (`poolTimeout` default, 60) | 0 | peak 2; 24 of 24 | 2, then 0 at 110 s | 1, then 0 |
| `poolMin: 0, poolMax: 2, poolIncrement: 1, poolTimeout: 20` | 0 | peak 2; 24 of 24 | 2, then 0 at 30 s | 1, then 0 |
| `poolMin: 1, poolMax: 2, poolIncrement: 1, poolTimeout: 20` | 1 | peak 2; 24 of 24 | 2, then 1 at 30 s | 1, then 1 |
| `poolMax: 4` over the cap, `queueTimeout: 5000, poolTimeout: 20` | 0 | peak 2; 6 served, 18 `ORA-02391` | 2, then 0 at 40 s | 1, then 0 |
| The PDB full, 1 session free; `poolMax: 2, poolTimeout: 20, queueTimeout: 5000` | — | peak 1; 2 of 8 served; 1 `NJS-500` (`NJS-521`, end-of-file), 5 `NJS-511` (`ORA-12523`) | | |
| The same, the PDB's sessions then freed | — | peak 2; 8 of 8 | 2, then 0 at 35 s | |

Neither pool ever held more than the cap, and with `min` 0 neither opened a session before the first request. Closing a pool closed all its sessions at once.

**DRCP, locally** (optional): Oracle Free runs it. Its pool, once started, is `SYS_DEFAULT_CONNECTION_POOL`, sizes 4 to 40, idle 300 s.

| Check | Python | Node |
|---|---|---|
| In `v$session` | Yes: 2 rows, `SERVER = POOLED`, under the user | The same |
| Against `SESSIONS_PER_USER` | Yes: at a pool maximum of 4, 4 requests served and 4 refused with `ORA-02391` | The same |
| The client pool idle 30 s | 2 held (no `timeout` set) | 2 held (`poolTimeout: 20`; 30 s is within its sweep) |
| A second client as the same user, after the first closed its pool | Every request refused (`ORA-02391`): the first client's 2 pooled sessions stayed cached under the user, `INACTIVE`, still counted. In a trial run they were still there after more than 8 minutes | Not run |
| The PDB full of dedicated sessions | Pooled sign-ins refused by the listener (`DPY-6000`, like `ORA-12523`) | Not run |

On Autonomous Database the DRCP spike found pooled sessions outside the 30, so Oracle Free's DRCP doesn't stand in for the cloud's. What it does show: cached pooled sessions keep counting against their user's cap after the client lets go.

## Findings

1. **ADR 0010's claim needs a correction.** Python's and Node's pools hand idle sessions back when an idle timeout is set: `timeout` (Python, default 0, never) and `poolTimeout` (Node, default 60 s). The pool closes them on its own, without a request. The DRCP spike saw them held because Python's timeout was unset and the idle time (30 s) was shorter than Node's default.
2. **Idle sessions linger up to twice the timeout.** At 60 s, a quiet service's sessions are back 110–115 s after its last request. Each pool's maximum still bounds what it holds, so the budget counts caps, not timings.
3. **`min` must be 0,** or the pool holds `min` sessions for good.
4. **Maximum equals cap, exactly.** Above the cap, requests that could have waited for a held session fail with `ORA-02391` instead, in either driver and either of Python's wait modes. Below it, the pool waits and the cap is never reached.
5. **Retries are needed at the pool, not only at connect.** When the database refuses a new session, both pools hand the error to requests already waiting. Errors seen: Python `ORA-02391`, `DPY-4011`, `DPY-6005` with `DPY-6000` (like `ORA-12523`); Node `ORA-02391`, `NJS-500`/`NJS-521`, `NJS-511` with `ORA-12523`. As whoami's Go: retry for about 3 s with backoff, then answer 503.
6. **DRCP doesn't help Python or Node.** Oracle Free counts pooled sessions per user, and keeps them cached under the user after the client lets go, refusing that user's next client. Nothing here changes ADR 0010's rejection.

## The budget for Phase 2

Caps are each runtime user's profile (`svc_app_N`); a service with a scheduled job takes one more for it. Every pool: minimum 0, maximum its cap, idle sessions closed after 60 s.

| Consumer | Language | Cap (profile) | Pool | Held while quiet | At most |
|---|---|---|---|---|---|
| ADMIN | | 1, kept free | | 0 | 1 |
| Oracle's own jobs (SYS) | | 2, kept free | | 0–1 | 2 |
| Keycloak | Java | 5, pinned (`svc_keycloak`) | 5/5/5 | 5 | 5 |
| whoami | Go | 2 (`svc_app_2`) | `SetMaxOpenConns(2)`, 60 s idle | 0 | 2 |
| Pages | TypeScript | 2 (`svc_app_2`) | `poolMin: 0, poolMax: 2, poolIncrement: 1, poolTimeout: 60, queueTimeout: 5000` | 0 | 2 |
| Quake watch: its job, every 15 min, and requests | Rust | 3 (`svc_app_3`) | `set_min_connections(0)`, `set_max_connections(3)` | 0 (idle timeout untested, ADR 0010) | 3 |
| The lottery calculator: its daily fetch, its post-draw job, and requests | Python | 3 (`svc_app_3`) | `create_pool(min=0, max=3, increment=1, timeout=60, getmode=TIMEDWAIT)` | 0 | 3 |
| Accounts | Python | 2 (`svc_app_2`) | `create_pool(min=0, max=2, increment=1, timeout=60, getmode=TIMEDWAIT)` | 0 | 2 |
| **The services' caps** | | **12 of 22** | | | |
| The migration runner, at deploys | Python | 1 at a time (`svc_owner`, or ADMIN for the admin folder) | | 0 | 1, borrowed |
| The keep-alive, a second a day | | 1 (`one_session`) | | 0 | 1, borrowed |
| The backup, at night | | 3 (`db_backup`), starts only with 6 free | | 0 | 3, borrowed |
| **Everything at once** | | | | **5–6** | **25 of 30** |

**It fits.**
- The services' caps add up to 12, 10 under the 22. The blog (Rust, Later) at 2 would make 14, leaving 8.
- With every service at its cap, Keycloak's 5 and Oracle's 2, 11 are free, so the backup's check for 6 passes even then. With the backup, a deploy's migration and the keep-alive as well, 25 are in use and 5 spare, the 3 kept free not counted among them.
- While quiet, only Keycloak's 5 (and an Oracle job now and then) are held.
- `svc_app_3` is a new profile; CI's check (`tools/migrate/session_budget.py`) already accepts any `svc_app_N` that caps at N.
- If it hadn't fit, the options would have been: lower caps (2 for the two jobs' services, the job sharing with requests); a second Always Free database (a second ADR 0010 budget, but a second backup, drill, keep-alive and alarm set); or DRCP, which this spike and the DRCP spike both argue against.
