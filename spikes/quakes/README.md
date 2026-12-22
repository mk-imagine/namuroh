# Quake watch (spike, throwaway)

> **Archived.** This spike's code is under the tag `archive/spike-quakes` (`git checkout archive/spike-quakes`), and isn't reused in v2; its measurements stay in `results/`. The Run steps below need that checkout.

Rust's first service, quake watch (Phase 2, Stage 3, #200), reduced to what wasn't known: a contract server in Rust (#44), Rust's token checks (#39), the beta `oracledb` crate's pool against its cap (ADR 0002, ADR 0010, #12), the outbound fetch's rules (#196), a scheduled job inside the service, and the image. It's a proof, not the service: its contract (`contract/`) is quakes-like, and its schema is made by a script, not migrations. Its results became ADR 0021 (fetching outside data) and revisions of ADRs 0002, 0007, 0008 and 0010, accepted 2026-12-19.

**Status (2026-12-18):** done, on Oracle Free, locally (Linux arm64). The service passes the conformance suite, 109 of 109 with two additions for numbers and queries, and real Keycloak tokens; its job fetched USGS for real twice, and every failure was tried against a stub. Each question's answer is below, with its numbers.

## Questions and answers

| # | Question | Answer | Recommendation |
|---|---|---|---|
| 1 | A contract server in Rust (#44) | **Yes.** axum 0.8, typify's types, and every body and query checked against `contract.json` with the `jsonschema` crate: **109 of 109** conformance checks, no token in the log. typify's types alone fail 17 (every number range) | ADR 0008 revision: Rust checks against the schema at runtime, and enables serde_json's `float_roundtrip`. Move the spike's number and query checks into `tools/conformance/` |
| 2 | Token checks (#39) | **jsonwebtoken 12.0.0**, the gateway's, with a key cache of our own: 47 of 47 token checks; 50 unknown key IDs cost 1 fetch; a new key accepted at once; a slow issuer costs at most 2.0 s. Real Keycloak tokens: 9 of 9 | ADR 0007 revision: jsonwebtoken with the cache from `src/token.rs` |
| 3 | Oracle (ADR 0002, #12) | **The crate works,** but its pool has no idle timeout and no wait timeout. Alone it held its peak (2) for 240 s idle; with the service's reaper, 0 at 69 s. With the job writing 500 rows every 10 s beside 8 readers: peak 3, the cap; 31,663 requests, all 200 | ADR 0010 revision: semaphores in front of `acquire()` (cap less one for requests, one for the job) and a reaper, until the crate has an idle timeout (`oracle/rust-oracledb#72`) |
| 4 | The outbound fetch (#196) | **reqwest with rustls holds**, against every failure tried on a stub; USGS answers `If-Modified-Since` with **304**. Its data is public domain, credit "U.S. Geological Survey"; no robots.txt (404) and no published rate limit | New ADR 0021: the fetch's rules, with each source's terms recorded |
| 5 | The scheduled job | **A tokio interval in the service**, awaited, missed ticks skipped, a row lock across instances. SIGTERM: `docker stop` 299 ms idle, 225 ms with a fetch hanging. "As of" is in the database, read with every list | In ADR 0021 |
| 6 | The image | **69.8 MB** uncompressed, **15.9 MB** compressed, arm64, built as CI builds the gateway (62.7 MB) | The gateway's Dockerfile pattern as it is |

## What was built

| Piece | File | What it does |
|---|---|---|
| The contract | `contract/contract.json`, `contract/openapi.yaml` | `GET /quakes`, public, with six query filters (magnitude, a box that may cross the antimeridian, a limit); optional fields; coordinates as numbers. `GET` and `POST /places`, signed in |
| Generated types | `gen/` (typify 0.10.2, S4's program), `src/contract.rs` (committed copy) | ADR 0008's Rust settings, unchanged. The build generates them afresh; the committed copy is for reading |
| Request checks | `src/check.rs` | Every body and query checked against `contract.json` with the `jsonschema` crate, then typed by serde |
| Token check | `src/token.rs` | jsonwebtoken 12 for the signature and claims; a key cache of its own |
| The pool | `src/db.rs` | The crate's pool behind two semaphores and an idle reaper; retries on a refused connection |
| The fetch | `src/fetch.rs`, `feed.schema.json` | reqwest with rustls: timeouts, 3 attempts, `Retry-After`, `If-Modified-Since`, the feed checked against a schema |
| The job | `src/job.rs` | A tokio interval inside the service; writes under a row lock |
| Routes, start, stop | `src/web.rs`, `src/main.rs` | axum 0.8; SIGTERM stops the server, then the job, then the pool |
| Harness | `compose.yaml`, `py/`, `conformance/`, `run-*.sh`, `keycloak*.{sh,yaml,py}` | Oracle Free, the throwaway schema, a stand-in feed, the suite with two additions, the session counts, real Keycloak tokens |

## Run (local only, Docker only)

```sh
docker build --target test --build-context contract=contract spikes/quakes   # rustfmt, clippy, 17 unit tests
spikes/quakes/run-conformance.sh          # the suite, with numbers and queries; about 5 minutes from cold
SKIP_SCHEMA_CHECK=1 spikes/quakes/run-conformance.sh   # the mutation: generated types alone
spikes/quakes/run-e2e.sh                  # the job against the stand-in feed, then SIGTERM; about 6 minutes
JOB_EVERY=10 LOAD_S=60 IDLE_S=60 spikes/quakes/run-sessions.sh   # the job beside requests; about 6 minutes
JOB_EVERY=900 LOAD_S=60 IDLE_S=180 spikes/quakes/run-sessions.sh # the reaper, 60 s; about 10 minutes
DB_IDLE_TIMEOUT=0 JOB_EVERY=900 LOAD_S=30 IDLE_S=120 spikes/quakes/run-sessions.sh   # the crate's pool alone
spikes/quakes/keycloak-check.sh           # real exchanged tokens from the local stack's Keycloak
```

Each script starts its own Compose project and removes it afterward. Real requests to USGS were made by hand and by one run of the service with `FEED_URL` unset (below), never by a script.

## Results

Oracle Free in Docker (`gvenzl/oracle-free`, pinned as the root `compose.yaml` pins it), locally, 2026-12-18.

### 1. A contract server in Rust (#44)

**Yes: axum 0.8 with typify's types and a runtime check against `contract.json`, 109 of 109 conformance checks** (5 skipped: the contract has no path parameters and no conditional writes), with none of the 68 tokens the suite sent in its log.

| Checks | Count |
|---|---|
| Token checks at `GET` and `POST /places` (below) | 47 |
| Responses for a new user match the contract (`{"places": []}`) | 2 |
| `GET /quakes` answers with no token, and matches the contract | 1 |
| Bodies (`POST /places`): `null`, an array, a string, each required field missing or `null`, each of the wrong type, `name` too short and too long, each number just past each bound, not JSON, two values, empty; an unknown field accepted | 27 |
| Queries (`GET /quakes`): each filter's example alone, all of them with an unknown parameter; each just past each bound, not a number, not an integer, given twice | 32 |

**Checked against the schema, not by hand.** Each body and query goes through the `jsonschema` crate (0.37.4, draft 2020-12, no default features, so no remote `$ref`s) against `contract.json`, compiled once at start, then into typify's type (`src/check.rs`). A query is read one declared parameter at a time, as its schema's type, into a JSON object that is then checked like a body; `openapi.yaml`'s query parameters point at the properties of one `$defs/QuakeQuery`, so the schema holds them in one place. Hand-written checks were rejected as the same drift TypeScript rejected (ADR 0008, rule 3); typify's types alone were tried and fail (below).

**The generated types alone** (`SKIP_SCHEMA_CHECK=1`, a mutation, not committed): **17 failures**, every number range in a body or a query:
- typify checks string lengths and patterns, as newtypes (`NewPlaceName`, `QuakeId`), and `limit`'s `minimum: 1` only because it maps to `NonZeroU64`;
- it maps `type: number` to a plain `f64`, so `latitude: 90.00000000000001` was **saved and answered 201**, a response that breaks the contract; `limit=501` and `min_magnitude=10.000000000000002` were answered 200.

**Found by the suite: serde_json's default float parsing.** The first full run failed 2 checks: `radius_km` `0.9999999999999999` (the nearest double under the minimum, 1) was saved as `1.0`, and `2000.0000000000002` as `2000.0`. serde_json without its `float_roundtrip` feature reads some decimals to a neighboring double, so the value checked and saved isn't the value sent. With `float_roundtrip`, all pass. Any Rust service reading numbers needs it.

**What the suite lacked,** added in the spike (`conformance/`), as a plugin and a test file over the suite's own image:
- `type: number`: the suite builds valid and broken values only for strings, integers, booleans and arrays, and stopped at `NewPlace` ("can't build a value"). The plugin builds the minimum itself as the valid value, so inclusive bounds are tried, and the nearest double past each bound as broken ones (`math.nextafter`);
- query parameters: the suite checked none. `test_query.py` reads them from `openapi.yaml`, each with an `example`.

Both belong in `tools/conformance/` with Stage 3's first slice.

**Other friction:** typify makes a newtype per constrained string even when two shapes share the constraint (`NewPlaceName`, `PlaceName`), so a value moves between them with `try_from`; and its pattern checks need `regress` at runtime, beyond ADR 0008's "serde and serde_json". Neither is a reason to drop it.

### 2. Token checks (#39)

**jsonwebtoken 12.0.0** (`rust_crypto`, the gateway's own, for logout tokens), **with a key cache of our own** (`src/token.rs`, about 100 lines with its checks). openidconnect never refreshes keys (ADR 0007), and jsonwebtoken fetches none: it verifies against a `JwkSet` it's handed, so the cache is ours either way, as in Python and TypeScript.

ADR 0007's items:
- item 2: `Validation::new(RS256)`, and the header's `alg` must be RS256 before a key is looked up. `alg: none` fails while the header is read (jsonwebtoken has no `none`); HS256 fails as `InvalidAlgorithm`;
- items 3–5: `set_issuer`, `set_audience` (a string or an array), `set_required_spec_claims(["exp", "iss", "aud"])`, `leeway` 5 s, `validate_nbf`;
- items 6–7: `namuroh_uid` as a lowercase UUID (401) and the group in `groups` (403), by hand, read as JSON values so a wrong type is a refusal, not a decode error;
- item 9: the keys fetched at start (every 5 s until the first success), then every 15 minutes, keeping the old ones on a failure; on an unknown key ID, a refresh at most once a minute, counted apart from the timer's, the request waiting at most 2 s; one refresh at a time, so concurrent unknown IDs wait for it rather than fetching too;
- item 12: the log gets the error kind (`InvalidSignature`, `ExpiredSignature`, …), never the token.

**Conformance's token cases, at both secured operations: 47 of 47.** 34 refusals with 401, `WWW-Authenticate: Bearer` and the error shape (17 cases each: no header, another scheme, no token, not a JWT, the four forgeries, expired past the leeway, no `exp`, another issuer signed with the real key, no `iss`, another audience, no `aud`, no `namuroh_uid`, one that isn't a UUID, one in capitals); 4 with 403 (another group, no groups); 8 acceptances (the audience in an array, unread claims, `bearer` in lower case); the key rotation, accepted with no restart.

**The key cache, against a key server that counts fetches** (unit tests, as `spikes/ts-service/check/remote-jwks.ts` did for jose):

| Case | Result |
|---|---|
| 50 unknown key IDs within a minute | All refused, **1 fetch** |
| A key published just after the last fetch | **Accepted at once** (jose waited 30 s: its cooldown counts every fetch) |
| The issuer down after start | Known keys still accepted, **no fetch per request** |
| The issuer slow (5 s) | The request refused after **2.0 s**; the next unknown key ID within the minute refused at once |

### 3. Oracle with the `oracledb` crate (ADR 0002, #12)

**The crate works as a service's driver, with two gaps the service has to fill: its pool has no idle timeout and no wait timeout.** 26.0.0-beta.6, thin (no Instant Client), against Oracle Free; the runtime user `svc_quakes_app` on a profile capping it at 3 sessions, as `svc_app_3` will.

**The pool's settings:** `set_min_connections(0)`, `set_max_connections(3)`, `set_connection_increment(1)`. Those are all the crate has (beta.6 and beta.7, read from their sources): no idle timeout, and `acquire()` blocks on a channel until a session is free, with no wait timeout. The crate is blocking, so each call runs on tokio's blocking threads (`spawn_blocking`). The spike adds three things in `src/db.rs`:
- **two semaphores in front of `acquire()`:** the cap less one (2) for requests, 1 for the job. A request waits at most 5 s for a permit, then gets 503; `acquire()` itself never waits on a full pool, so no blocking thread is stuck;
- **an idle reaper:** every 15 s, if no permit is out and nothing has been used for `DB_IDLE_TIMEOUT` (60 s), it drops the whole pool, closing its sessions; the next call opens a new one. So sessions close 60–75 s after the last use;
- **retries on a refused connection** (as ADR 0010 requires), about 3 s in all, except for a bad password or a locked account.

**The statements, all with numbered binds:**

| Statement | How | Measured |
|---|---|---|
| Upsert 500 rows | One `MERGE … USING (select :1 … from dual)` sent as one batch (`execute_batch`), updating a row only if its `updated_ms` changed; null magnitudes and places among the rows | 24–237 ms for 500 (median 50 ms over 19 runs beside 8 readers); 3 ms for 53 unchanged rows |
| Delete old rows | `delete from quakes where time_ms < :1`, in the same transaction, after the merge | The 40-day-old row gone, 550 left |
| Filtered reads | Built from the filters given: magnitude, a box with an `OR` when it crosses the antimeridian, `fetch first :n rows only`, newest first | p50 8.4–14 ms, p95 12.8–26.1 ms under 8 readers (below) |
| Insert returning | `insert … returning id, to_char(created_at, …) into :6, :7` | The id and the time back in one round trip |
| The job's lock | `select … from feed_state where id = 1 for update nowait`; `ORA-00054` means another instance is writing | |

Two things to know: the spike gives each bind its own number, never using one twice in a statement (a repeat wasn't tried); and `RETURNING … INTO` needs placeholder values of the returned types bound first (`&0u64`, a 40-space string), then reads them with `returned_data()`, one `Row` per row returned.

**Sessions held**, counted as `pool-sessions` counts them: a `SYSTEM` connection reading `v$session` for `SVC_QUAKES_APP` every 0.2 s under load and every second while idle. Each run: start, then 8 readers on varied filters with no pause (load), then idle, then one request, then idle again. The stub served 500 features.

| Run | Start | Load | Idle | One request | Idle again |
|---|---|---|---|---|---|
| **The job every 10 s beside the readers**, reaper 60 s (`results/job-beside-requests.jsonl`) | 1 (the job's first run) | **peak 3**, the cap: 2 for requests, 1 for the job. 31,663 requests in 60 s, all 200; p50 14.0 ms, p95 26.1 ms; 19 writes of 500 rows, none skipped, none overlapping | 3 for 60 s: the job's run every 10 s keeps the pool in use | | 3 |
| **The reaper, 60 s**, the job every 15 minutes (`results/idle-reaper-60s.jsonl`) | 1 | peak 2. 47,170 in 60 s, all 200; p50 9.4 ms, p95 17.0 ms | **2, then 0 at 69 s** (log: "closed the idle pool", 2 sessions, 68 s idle) | 200 in 35.2 ms, opening a new pool: 1 session | **1, then 0 at 69 s** |
| **The crate alone,** reaper off (`results/idle-crate-alone.jsonl`) | 1 | peak 2. 27,543 in 30 s, all 200; p50 8.4 ms, p95 12.8 ms | **2 for 120 s, never fell** | 200 in 2.6 ms, on a held session | **2 for 120 s** |

**So:** sessions never passed the cap of 3 and no request got 503 or a database error, with the job writing every 10 s. The crate alone holds its peak for good, as python-oracledb did with `timeout=0`; the reaper hands every session back about a minute after the last use, and the first request after costs about 33 ms more, for a new connection. Unlike a per-session idle timeout, the reaper waits until the whole pool is quiet: a service with a request every few seconds, or a job every 10 s as in the first run, keeps its peak. At 15-minute runs that's no concern.

The slower writes in the first run (1.3–4.0 s, 4 of 19) came while another Oracle Free started on the same machine; a run taking longer than the interval skipped the missed tick, as it should.

**beta.7** (released 2026-12-17) has the same pool settings, so the same gaps. It also removes `Config::set_user()` and `set_password()` for `set_credentials()`, replaces chrono with jiff, and makes timestamp constructors return `Result`. The spike stayed on beta.6, as ADR 0002 pins it; the move is #72's first update.

### 4. The outbound fetch (#196)

**reqwest 0.12 with rustls (no OpenSSL) and gzip, with #196's rules, holds against every failure tried, and USGS answers `If-Modified-Since` with 304.**

- **Timeouts:** connect 5 s, each attempt 30 s, on the client.
- **Attempts:** at most 3, only on a network error, a timeout, a 5xx or a 429; backoff 2 s then 4 s, each times a random 0.5–1.5; `Retry-After` in seconds honored up to 60 s, a longer one ending the run. Any other status, and a body that breaks the schema, ends the run at once.
- **User agent:** `namuroh-quakewatch/0.1 (+https://namuroh.com)`, set on the client, so every request carries it (the stub recorded it).
- **Conditional:** `If-Modified-Since` with the last `Last-Modified`, stored in the feed's row; a 304 moves `as_of` on and changes nothing else.
- **Validation:** `feed.schema.json`, the part of the feed the service reads (an open schema, like the contracts), checked with the same `jsonschema` crate before anything is written. A body that breaks it is refused whole.

**USGS, 2026-12-18 (UTC), 7 requests in all** (the three below by `curl`, two by the service, and two reads of usgs.gov's pages for the terms):

| Time | Request | Answer |
|---|---|---|
| 22:42:10 | `GET /robots.txt` | **404**: earthquake.usgs.gov has no robots.txt (RFC 9309: no restrictions) |
| 22:42:15 | `GET …/summary/2.5_day.geojson`, gzip | **200**, 50 features, 36,109 bytes (5,618 gzipped). `cache-control: public, max-age=60`, `expires` 60 s on, `last-modified: Fri, 18 Dec 2026 22:42:00 GMT`, no ETag, `access-control-allow-origin: *`, served by CloudFront (`x-cache: Hit from cloudfront`, `age: 15`) |
| 22:42:23 | the same, `If-Modified-Since: Fri, 18 Dec 2026 22:42:00 GMT` | **304**, no body, the same cache headers |
| 23:15:16 | the service's first run (`FEED_URL` unset, so USGS) | **200**, 53 features, written in 60 ms; `last_modified` stored |
| 23:16:46 | its next run, 90 s on, with `If-Modified-Since` | **200** (USGS had regenerated the feed at 23:16:00), 53 features, none changed, so 0 rows merged |

Terms, read the same day: USGS's Copyrights and Credits page: "USGS-authored or produced data and information are considered to be in the U.S. Public Domain", with credit asked as "Credit: U.S. Geological Survey". The GeoJSON page says the feeds are "Updated every minute" and "intended to be used as a programatic interface for applications"; it states no rate limit, and its "Feed Life Cycle Policy" link (`/earthquakes/feed/policy.php`) answers 404. Nothing read says the data must not be used for safety decisions; the service's own notice says it.

USGS regenerates the feed every minute, so at 15-minute runs a conditional request almost always gets 200. It still costs nothing, and the rule stands for daily sources.

**Failures, against local stubs, never USGS.** Unit tests (`src/fetch.rs`, an in-process stub):

| The stub | Attempts | Result |
|---|---|---|
| 500 every time | 3 | Refused after the third |
| 503, then the feed | 2 | The feed |
| 429 with `Retry-After: 1`, then the feed | 2 | The feed, after at least 1 s |
| 429 with `Retry-After: 3600` | 1 | The run ends; the next run tries again |
| 404 | 1 | Refused, not retried |
| A server that never answers, the timeout at 300 ms | 3 | Refused in under 3 s |
| Not JSON; a latitude of 200; a feature without `time`; `features` renamed | 1 each | Refused whole, not retried |
| 304 | 1 | Not modified |

End to end (`run-e2e.sh`: Oracle Free, the service, a stub feed served from the saved sample, the job every 5 s), 19 of 19 checks:

| Step | Requests to the stub | Rows | `as_of` | Recorded |
|---|---|---|---|---|
| The first good feed | 1 | 50 | set | |
| 500 every time | 3 in one run | 50, unchanged | unchanged | `failures` 1, `status 500 Internal Server Error` |
| A maintenance page (HTML, 200) | 1 | unchanged | unchanged | `the feed isn't JSON: expected value at line 1 column 1` |
| A latitude of 200 | 1 | unchanged | unchanged | `the feed breaks its schema at /features/3/geometry/coordinates/1: 200 is greater than the maximum of 90` |
| 429, `Retry-After: 1` | 3 in one run | unchanged | unchanged | `status 429 Too Many Requests` |
| 304 | 1 | unchanged | moved on | the last fetch unchanged |
| 500 features, and a row 40 days old put in by hand | 1 | 550: 500 merged beside the 50, the old row deleted | moved on | |
| The same 500 again | 1 | 550, updated in place | moved on | |

Reads in the same run: `as_of` and `source_generated` on every answer; 8 quakes with no magnitude and place came without those fields, not as `null`; `min_magnitude=4.5` (12 quakes), a box (7), a box across the antimeridian, `min_longitude=170&max_longitude=-170` (6), `limit=3`, and newest first, each checked against the coordinates returned.

### 5. The scheduled job

**A tokio `interval` inside the service, awaited in its own loop** (`src/job.rs`). Chosen over a scheduling crate (cron expressions and dependencies for one fixed interval, and overlapping runs unless guarded) and over the host's timer or a separate container (a second thing to deploy and configure, with the state still in the service's schema).

- **No overlap:** the loop awaits each run before the next tick, and `MissedTickBehavior::Skip` drops ticks missed during a long run instead of bunching them. Across instances, as in an overlapping deploy (#65), the write takes the feed's row with `SELECT … FOR UPDATE NOWAIT`; a second writer gets `ORA-00054` and skips.
- **Its own session:** the job's permit is separate from the requests' (below), so the job never waits behind requests, and requests never lose their two to the job.
- **SIGTERM:** the server stops taking requests, a fetch in flight is dropped (it's an `async` future), and a write in flight is awaited, bounded at 8 s, inside Docker's 10 s. Measured: `docker stop` took **299 ms idle** and **225 ms with a fetch hanging** on a stub that never answers (the log says "dropped a fetch in flight"). A write in flight wasn't caught mid-run: writes took 24–127 ms.
- **As of:** the feed's row (`checked_ms`, `fetched_ms`, `generated_ms`, `last_modified`, `failures`, `last_error`) is read with every list, so `as_of` survives restarts and holds across instances. The first run waits until `JOB_EVERY` after the stored `checked_ms`, so a restart doesn't fetch early.

### 6. The image

**69.8 MB uncompressed, 15.9 MB compressed, linux/arm64**, built here as CI builds the gateway: a plain `docker build` on an arm64 machine (CI's runners are `ubuntu-24.04-arm`), from the gateway's pinned images (`rust:1.100-slim-trixie` to build, `gcr.io/distroless/cc-debian13:nonroot` to run), with its release profile (`lto`, `codegen-units = 1`, `strip`). The binary is 10.7 MB; the gateway's image is 62.7 MB. The `test` stage runs rustfmt, clippy with warnings as errors, and 17 unit tests.

- Two crypto libraries are compiled in: reqwest's rustls uses ring, and `oracledb` turns on rustls's default aws-lc-rs. Each passes its own provider explicitly, so rustls doesn't panic over two, but aws-lc-sys needs a C toolchain in the build and costs build time and size. Not fixable from the service; worth an upstream issue, as `oracledb` could take rustls without default features.
- 300 crates in the build's tree (`cargo tree`), 103 of them under `jsonschema`, many shared.
- Release builds are slow: the last step, LTO with one codegen unit, ran about 3 minutes on one core here. CI's cache mounts don't survive between runs, as for the gateway.

## What surprised

- **The `oracledb` crate's pool has no idle timeout and no wait timeout** (beta.6 and beta.7). The service fills both gaps itself (question 3). An idle timeout belongs in the crate, as `oracle/rust-oracledb#72` ("Support pool idle timeout and maximum connection lifetime", open since 2026-11-06) asks; the reaper goes when it lands. A wait timeout for `acquire()` is `oracle/rust-oracledb#118` ("Pool::acquire() blocks with no time limit when the pool is at max_connections", filed 2026-12-19); the semaphore in front of `acquire()` goes when it lands.
- **serde_json's default float parsing** read `0.9999999999999999` as `1.0`, so a value under a schema's minimum passed the check and was saved. `float_roundtrip` fixes it.
- **typify doesn't enforce number ranges**, and its generated patterns need `regress` at runtime.
- **The conformance suite had no `type: number` support and no query checks.** Both were added in the spike, as a plugin over the suite's image.
- **Two crypto libraries are compiled in** (ring for reqwest, aws-lc-rs through `oracledb`'s rustls defaults).
- **USGS publishes no robots.txt and no rate rules,** and its feed page links a "Feed Life Cycle Policy" that answers 404. The feed is regenerated every minute, so at 15-minute runs a conditional request almost always gets 200: the service's two runs 90 s apart both did.
- **beta.7 came out the day before** (2026-12-17), with breaking changes outside the pool.

No driver problems needed the fallback (`oracle-rs`): every statement the service needs ran on beta.6.

## A slice plan for Stage 3

Like pages' three slices: each ends in production, with the platform's checks covering it.

**Slice 1: the fetch job and the public reads.** Rust's proof of concept, as pages' first slice was TypeScript's.
- `contracts/quakes/`: `GET /quakes` (public), its filters in `$defs/QuakeQuery`, `as_of` in every answer.
- Migrations: `_admin` creates the profile `svc_app_3`, `svc_quakes` and `svc_quakes_app` (#193's budget line); `svc_quakes` holds `quakes`, `feed_state` and its grants. Its schema joins the nightly backup and the drill's fingerprint.
- `services/quakes/`: axum, typify, `jsonschema` against the contract with serde_json's `float_roundtrip` (ADR 0008, rules 4 and 5); the pool behind its semaphores and reaper (ADR 0010); the job and the fetch under ADR 0021; the image built and tested in CI as the gateway's is, and its database tests against Oracle Free.
- `tools/conformance/`: the spike's number and query checks move in; CI's `conformance` job runs quake watch. The suite needs a secured operation for its token checks, so the token check (ADR 0007) comes in slice 3 with the first one.
- The gateway: `SERVICES` gains `quakes`, and `PUBLIC_READS` gains `quakes=/quakes`.
- The alarm on staleness (2 h, or 3 failed validations in a row), with the way it's read decided here.
- #72's first `oracledb` update, beta.7, as its own PR once the service's database tests exist: the first time CI and the TLS check on namuroh-dev gate it.
- Production: as of this slice, quake watch fetches from USGS every 15 minutes and answers `/api/quakes/quakes`, with no screen yet.

**Slice 2: the `/quakes` screen,** with its pre-rendered shell and the notice.
- The app's route `/quakes`, rendered from the contract's generated types: a list with the filters, the data's `as_of` time, and a "stale" note past 2 h.
- The pre-rendered shell (ADR 0019's renderer): title, description, the notice ("for demonstration and entertainment purposes only, not for safety decisions"), USGS's credit ("U.S. Geological Survey"), and a loading indicator, in HTML and CSS. A direct visit, or a link preview, shows it before the app loads; if the service is down or slow, the page says so.
- A demonstration placeholder for pages' Markdown, so a page can embed it (Stage 2's rule: the pages service never calls quake watch).
- The browser test: the shell, the list, a filter, and the service stopped.

**Slice 3: saved places,** for signed-in users.
- Keycloak: a `quakes` audience for the gateway's token exchange, and the group that may save places (#27).
- The token check (ADR 0007's revision): jsonwebtoken with the key cache; the conformance suite's token cases at every secured operation.
- `GET`, `POST` and `DELETE /places`, keyed by `namuroh_uid`, at most 20 each; `GET /places/{id}/quakes`, the quakes within the place's radius (the distance in SQL, or in Rust over the box's rows).
- The notice gains "saved places are not considered secure in any way".
- The drill's fingerprint covers `places`.
