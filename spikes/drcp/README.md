# Spike: DRCP for the connection budget

> **Archived.** This spike's code is under the tag `archive/spike-drcp` (`git checkout archive/spike-drcp`), and isn't reused in v2. The Run steps below need that checkout.

**Status (2026-12-11):** done. DRCP isn't used; services use plain dedicated sessions (ADR 0010).

**Question:** can Database Resident Connection Pooling (DRCP) give services sessions on demand, shared between them, so the database's 30 sessions go further?

**Short answer:**
- DRCP is on by default in Always Free. A client opts in with `SERVER=POOLED` in its connect string.
- Pooled sessions aren't counted against the 30. They do share an undocumented ceiling of about 59 sessions with dedicated ones, and hitting it is far worse than hitting the 30.
- Oracle's pool can't be configured from ADMIN, and its listed maximum wasn't enforced.
- Only some drivers hand a session back between requests. Rust does, as documented. Go does too, without DRCP code to explain it. Python's and Node's pools keep their sessions while idle.

## Run

Everything runs in Docker from the Mac against namuroh-dev, with S1's `../s1/.env.cloud` (gitignored).

```
docker compose run --rm py info            # the pool's settings; one pooled connection
docker compose run --rm py burst 40        # 40 requests at once, each holding a session 3 s
docker compose run --rm py fill            # dedicated sessions until one is refused
docker compose run --rm py split 25        # 25 busy pooled sessions, then a dedicated fill
docker compose run --rm py profile-pooled  # a profile's cap against pooled sessions
docker compose run --rm py latency         # cost per request: dedicated and DRCP
./drivers.sh                               # Python, Go, Rust and Node, each as a throwaway capped user
```

`fill` and `burst` past about 40 can lock dedicated sign-ins out of the database for about 2 minutes (below).

## Results

namuroh-dev (Always Free, 26ai), from the Mac, 2026-12-11.

**The pool:** `SYS_DEFAULT_CONNECTION_POOL`, `ACTIVE`, sizes 0 to 40, idle sessions kept 300 s (`dba_cpool_info`). Changing it as ADMIN fails: `ORA-06550`, since ADMIN can't call `DBMS_CONNECTION_POOL`. The views `v$cpool_stats`, `v$cpool_cc_stats` and `v$cpool_conn_info` show no rows to ADMIN. The database is a cluster (`cluster_database` is `TRUE`), but namuroh-dev is open on one instance.

**Limits:**

| Check | Result |
|---|---|
| 10, 40 and 60 pooled requests at once, each holding 3 s | All succeeded, all at once (40: 3.0–3.9 s each; 60: 3.0–5.5 s). Peak 61 sessions: 60 pooled and 1 dedicated. A dedicated ADMIN sign-in during each burst worked (112–136 ms) |
| Dedicated sessions until refused, with 4 pooled cached | 30, then `DPY-4011: the database or network closed the connection`. All 30 kept working |
| The same, with 40 pooled cached | 19, then `DPY-6005: cannot connect`. The database then closed the already-open monitoring session, and 12 of the 40 pooled sessions vanished |
| A dedicated sign-in with 60 pooled cached | Refused at once: `DPY-6000: Listener refused connection` (like `ORA-12523`). Sign-ins worked again about 100 s later. The cached sessions then fell to 4 over about 4 minutes |
| 25 busy pooled sessions, then dedicated sessions until refused | 30 dedicated, then `DPY-4011`. All 30 kept working, and all 25 pooled requests succeeded. 55 sessions in all |
| `svc_go_app` capped at 2 by a profile, 5 pooled requests at once | 2 succeeded; 3 were refused at once with `ORA-02391`, not queued |

**Drivers.** Each ran as a throwaway user capped at 2 sessions, with the same connection class. It made 2 requests at once, then 30 one at a time, then idled 30 s with its pool open while a second client made 2 requests as the same user, then made one more request.

| Driver | Sessions held while idle | The second client | After idling | Per request (acquire, query, release) |
|---|---|---|---|---|
| Rust `oracledb` 26.0.0-beta.6 | 0 | Both succeeded | 11 ms | 8 ms |
| go-ora 2.9.0 | 0 | Both succeeded | 15 ms | 16 ms |
| python-oracledb 26.2.0, thin | 2 | Both refused (`ORA-02391`) | 16–21 ms | 16 ms |
| python-oracledb, with `POOL_BOUNDARY=TRANSACTION` | 2 | Both refused | 16 ms | 16 ms |
| node-oracledb 6.10.0, thin | 2 | Both refused | 16 ms | 8 ms |
| node-oracledb, with `POOL_BOUNDARY=TRANSACTION` | 2 | Both refused | 10 ms | 12 ms |

The Rust crate's source releases the session to DRCP whenever a connection returns to its pool. go-ora's source has no DRCP code: it accepts `SERVER=POOLED`, but has no connection class, and its `ResetSession` does nothing. So why its idle pool holds no sessions is unexplained.

**Cost per request,** python-oracledb, from the Mac:

| | Median | p90 |
|---|---|---|
| A query on a held dedicated connection (one round trip) | 8.1 ms | 10.8 ms |
| A query from a client pool over DRCP | 16.2 ms | 17.3 ms |
| A new dedicated connection per request | 137.8 ms | 144.5 ms |
| A new DRCP connection per request | 94.3 ms | 105.7 ms |

## Findings

1. **Pooled sessions aren't counted against Always Free's 30, but they share a ceiling of about 59 with dedicated sessions.** The ceiling is undocumented, and its exact value wasn't pinned down: 55 worked, 59 failed.
2. **The ceiling fails badly.** Below it, the 30 refuses only the new connection. At the ceiling, the database refused every dedicated sign-in for about 2 minutes and closed a session that was already open. A burst of pooled requests could take down Keycloak's connections.
3. **Oracle's pool can't be configured from ADMIN,** and its listed maximum (40) wasn't enforced: 60 ran at once. Idle pooled sessions stay up to 5 minutes, still counting toward the ceiling.
4. **Profiles cap pooled sessions per user,** refusing at once rather than queueing. So per-service caps would still work, with each pool's maximum set to its cap.
5. **Per-request sharing depends on the driver.** Rust's and Go's idle pools hold nothing. Python's and Node's keep their sessions, even with implicit pooling, so over DRCP they behave like dedicated sessions that happen not to count against the 30.
6. **DRCP costs little per request** (at most one more round trip, under 1 ms inside the region). It does save the cost of a new connection after an idle spell (94 ms against 138 ms from the Mac; about 60 ms dedicated inside the region, ADR 0001).

**Decided against DRCP,** for now:
- its benefit reaches only some languages;
- it rests on undocumented behavior;
- it fails badly when the ceiling is hit;
- the same dynamic sharing is possible with dedicated sessions, through client pools that close idle connections (ADR 0010).

It could be revisited for Rust services alone.
