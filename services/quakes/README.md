# quakes

Quake watch (Phase 2, Stage 3), in Rust, its first service: recent earthquakes from USGS's public feed, fetched on a schedule into its own schema (ADR 0021) and served from there. Its API is `contracts/quakes/` (ADR 0008); the gateway serves it at `/api/quakes/`. This is slice 1: the scheduled fetch and the public reads. Places and their notices come with the token check in slice 3.

- `GET /recent`: recent quakes, newest first, **to anyone, with no token.** The gateway forwards it with none, signed in or not (`PUBLIC_READS=quakes=/recent`); through it, `/api/quakes/recent`. Filters, each optional: `min_magnitude`; a box, `min_latitude`, `max_latitude`, `min_longitude`, `max_longitude`, where a `min_longitude` above `max_longitude` crosses the antimeridian; `since` (inclusive) and `until` (exclusive), RFC 3339; `limit`, 1 to 500, 100 by default, an integer as JSON Schema counts one, so `limit=5.0` and `limit=5e0` are 5 (ADR 0008); and `cursor`, the previous answer's `next`. Numbers and integers are read as JSON writes them, so `+4.5` (sent `%2B4.5`), `04.5`, `4.` and `.5` are refused (ADR 0008). The answer holds `as_of` (when the data was last confirmed current), `source_generated` (when USGS generated it), the quakes, and `next` when more follow. A query that breaks the contract gets 400. HEAD too. `Cache-Control: public, max-age=60`, as USGS's own feed.
- Every other path, unknown ones included, answers 401 with `WWW-Authenticate: Bearer`, so a caller learns nothing about which paths exist. Signed out, the gateway answers those itself. A database that can't give a session in time gets 503; any other failure 500, and only the log sees why.

The path says what it serves, `/recent`, and doesn't repeat the service's name through the gateway; slice 3 adds `/places/{id}/recent` beside it (ADR 0022).

**The data is USGS's, credited "U.S. Geological Survey", and not for safety decisions;** the contract's description says both.

## The fetch (ADR 0021)

A tokio interval inside the service, every `FEED_EVERY` (15 minutes), one run at a time, missed ticks skipped (`src/job.rs`, `src/fetch.rs`):

- Each attempt connects within 5 s and finishes within 30 s, with `User-Agent: namuroh-quakes/<version> (+https://namuroh.com)`, gzip, and `If-Modified-Since` and `If-None-Match` from the last good fetch; a 304 is a success. A body is read up to 5 MiB. Redirects aren't followed.
- At most 3 attempts, retrying only a network error, a timeout, a 5xx or a 429, after 2 s then 4 s (each times a random 0.5 to 1.5), or `Retry-After` in seconds up to 60 s; a longer one ends the run.
- The body is checked against `feed.schema.json` (what the service reads of the feed) before anything is built from it; a body that breaks it is refused whole, and counted as invalid.
- **A good fetch is one transaction:** the feed's row in `feed_state` locked (`FOR UPDATE NOWAIT`: another instance's job, in an overlapping deploy, skips), every feature merged by its USGS ID, rows older than `KEEP_DAYS` deleted, then the state. Only a good fetch deletes anything: the last good data stays however long USGS is down.
- A failure is counted (`failures`, and `invalid` for a body that failed validation), with why (`last_error`), and changes nothing else.
- The first run waits until `FEED_EVERY` after the stored `checked_ms`, so a restart or a deploy doesn't fetch early. On SIGTERM a fetch in flight is dropped and a write that has started finishes; the service stops within 8 s, inside Docker's 10.

**Only production fetches USGS,** through `quakes-egress`, the service's own proxy, which asks USGS for that one feed and nothing else (`services/egress`). `FEED_URL` has no default, and names the proxy in production, the local stack and CI alike. In the last two the proxy asks `quakes-feed`, a stand-in that serves `testdata/2.5_day.sample.json` with its times moved to now (`tools/fixtures/quakes_feed.py`). The tests run stubs of their own. No release holds the stand-in.

### The source's terms

| Source | Checked | robots.txt | License, credit | Rate rules |
|---|---|---|---|---|
| USGS, `earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_day.geojson` | 2026-12-18 | None: `/robots.txt` answers 404 (RFC 9309: no restrictions) | "USGS-authored or produced data and information are considered to be in the U.S. Public Domain"; credit asked: "U.S. Geological Survey" (usgs.gov, Copyrights and Credits) | None published. The feed's page says "Updated every minute"; its "Feed Life Cycle Policy" link answers 404 |

As recorded in ADR 0021 from the spike (`spikes/quakes/`). Checked again yearly, or when USGS's site changes.

### Staleness

The hourly check on the VM (`deploy/deployer/backup-age.sh`) runs `docker exec <quakes> /quakes feed-status`, which asks the liveness listener's `/feed` and prints the data's age in hours and the runs in a row that failed validation, `0.3 0`. It answers from what the job last read or wrote, in memory (`src/status.rs`), so the check costs no database session and needs no credential. Before the first good fetch, the age counts from the service's start. The check posts `quakes_age_hours` and `quakes_invalid_runs`; `infra/alerts.tf` alarms past 2 hours, past 2 invalid runs in a row, and when neither has arrived for 3 hours. See `deploy/README.md`.

## Files

- `src/main.rs` (the process, its subcommands and its shutdown), `src/web.rs` (the routes), `src/check.rs` (queries checked against the contract at runtime: ADR 0008), `src/db.rs` (the pool, its permits and reaper, the queries), `src/fetch.rs` and `src/job.rs` (the fetch and its schedule), `src/status.rs` and `src/liveness.rs` (the probes), `src/log.rs` (one JSON object a line, as the other services write), `src/config.rs`, `src/time.rs`.
- `src/contract.rs`: the types generated from the contract by typify (`gen/`), committed for editors and review; `tools/contracts/check.sh --write` regenerates it, and builds generate their own.
- `feed.schema.json`: what the service reads of USGS's feed; `testdata/`: a real day's feed, the tests' and the stand-in's.
- Its tables are in `migrations/svc_quakes/`, its users in `migrations/_admin/` (039 to 043). The runtime user, `svc_quakes_app`, has object grants alone: `quakes` to read and write, `feed_state` to read and update, so not the migration history and no later table (#224). Its profile is `svc_app_3`.

There's no token check in this slice: nothing it serves needs one. Slice 3 brings ADR 0007's, with its tests.

## Configuration

| Variable | Holds |
|---|---|
| `DB_DSN` | A full connect descriptor: plain TCP locally, TLS in the cloud |
| `DB_USER`, `DB_PASSWORD` | The runtime user, `svc_quakes_app`. `DB_PASSWORD_FILE` instead names a file, as production hands it over (ADR 0013) |
| `DB_SCHEMA` | `svc_quakes` |
| `DB_POOL_MAX` | The pool's maximum, 3 by default: the runtime user's profile cap (`svc_app_3`); at least 2 |
| `DB_IDLE_TIMEOUT` | Seconds of no use before the reaper closes the pool, 60 |
| `DB_REQUEST_WAIT` | Seconds a request waits for a session, 5, then 503 |
| `FEED_URL` | The feed; required, with no default. In the compose files, its path on `quakes-egress` |
| `FEED_EVERY` | Seconds between runs, 900; at least 60 |
| `KEEP_DAYS` | Days of quakes kept, 30 |

It listens on 8080. `/quakes healthcheck`, Compose's check every 2 s, asks the liveness listener on `127.0.0.1:8081`, inside the container alone: 200 while the API listens, and no log line.

## The pool (ADR 0010)

The `oracledb` crate, `=26.0.0-beta.7` (ADR 0002): minimum 0, maximum the cap, increment 1. Its pool has no idle timeout and no wait timeout, so the service adds both (`src/db.rs`):

- **Permits** in front of `acquire()`: the cap less one for requests, each waiting at most `DB_REQUEST_WAIT`, then 503; and one for the job, so the job never waits behind requests. Goes when `oracle/rust-oracledb#118` gives `acquire()` a wait timeout.
- **An idle reaper:** after `DB_IDLE_TIMEOUT` with nothing in use, it takes every permit, so nothing starts meanwhile, and closes the whole pool; the next call opens a new one. A quiet service holds no session. Goes when `oracle/rust-oracledb#72` gives the pool an idle timeout.
- A refused session (`ORA-02391` at the cap, a listener's refusal) is retried with backoff for about 3 s, then 503; a wrong password, a locked or expired account, or no `create session` isn't.

The crate's API is blocking, so every call runs on tokio's blocking threads. A failed call is rolled back before its session goes back to the pool.

## Build and tests

```sh
docker build --build-context contract=contracts/quakes services/quakes                 # the image
docker build --target test --build-context contract=contracts/quakes services/quakes   # rustfmt, clippy and the unit tests
services/quakes/test-db.sh                                                              # the database tests
tools/conformance/run.sh quakes                                                         # the conformance suite
```

- **The unit tests** run without a database or the internet: the configuration; queries against the contract (bounds, NaN, values a double away from a bound, a bad date-time or cursor, a parameter twice); the fetch against local stubs (a good feed and the headers sent, 304, three attempts on a 5xx, a 503 then good, `Retry-After` honored and a long one ending the run, other statuses not retried, a timeout, nothing listening, each kind of broken body refused whole and not retried, the size cap); the job against an in-memory store (each outcome's writes, a broken body never reaching a write, runs never overlapping with a fetch longer than the interval, the first run's wait, a stop dropping a fetch in flight); the permits and the reaper's hold on them; the probes; and the log's shape.
- **The database tests** (`tests/db.rs`) run against a throwaway Oracle Free with the repository's migrations applied, as `svc_quakes_app`: its grants (object grants alone, no schema privilege, not the migration history, no DDL, no other source); a good fetch then a 304; a body the schema refuses writing nothing and deleting nothing, a 503 leaving `invalid` as it was, then a good fetch deleting the old row; three invalid runs counted; a locked row making the job skip; the filters, the antimeridian, time bounds and paging by cursor; coordinates read back bit for bit; and the pool: no session at start and none once idle, at most the cap with requests past their wait refused, the profile refusing a pool set over its cap, no retry after a wrong password, and sessions measured with the job writing beside 8 readers.

`Cargo.lock` is made in the build's Rust image: `docker run --rm -v "$PWD/services/quakes:/w" -w /w rust:1.100-slim-trixie@sha256:… cargo generate-lockfile`.
