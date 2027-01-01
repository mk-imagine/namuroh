# ADR 0022: The quake watch service, its fetch and its staleness alarm

**Status:** Accepted (2026-12-19). Proposed 2026-12-19. **Revised 2026-12-22 by ADR 0025:** the hourly check reads the lottery calculator's stopgap the same way, from its slice 3. **Revised 2026-12-31 by ADR 0025** (accepted 2027-01-01): what that check prints. **Revised 2027-01-01 by ADR 0021** (proposed and accepted the same day): the service asks USGS through its own egress proxy (#201).
**Spike:** quakes. Results in `spikes/quakes/README.md`.
**Revises:** ADR 0002 (the Rust crate's pin, beta.7); ADR 0006 and ADR 0020 (`SERVICES` and `PUBLIC_READS` gain `quakes`); ADR 0009 (the drill checks the quakes runtime user).

## Context

Stage 3's quake watch is the first Rust service and the first to fetch outside data in production (ADR 0021). Its spike (#200, PR #238) settled the unknowns: the contract server, the beta driver, the pool, the fetch. Slice 1 is the scheduled USGS fetch and the public reads, end to end through the gateway. Undecided were:

1. its routes, and what is public;
2. its schema, its users and their grants;
3. how an alarm learns the data is stale, or the feed keeps failing validation;
4. what the drill checks for it.

## Decision

**1. One public route, `GET /recent` (`/api/quakes/recent` through the gateway).** Anyone may read it, with no token: `PUBLIC_READS=pages=/published/*,quakes=/recent`. GET and HEAD only, as for pages.

| Path | Through the gateway | Returns | Who |
|---|---|---|---|
| `GET /recent` (and HEAD) | `/api/quakes/recent` | Recent quakes, newest first, filtered by `min_magnitude`, a box (antimeridian included: `min_longitude` above `max_longitude`), `since` and `until`, at most `limit` (1 to 500, 100 by default), paged by `cursor`; with `as_of` and `source_generated` | Anyone, no token |

- **Each answer carries `as_of`,** the feed's `checked_ms`, read before the rows, so it's never newer than they are. `Cache-Control: public, max-age=60`, as USGS's own feed.
- **The cursor is `<time_ms>.<id>`, keyset paging** on `(time_ms desc, id desc)`: no offset, and a page holds steady while the job merges.
- **Every other path answers 401** with `WWW-Authenticate: Bearer`, as ADR 0020's services do without a valid token. Signed out, the gateway answers those itself, so a public pattern that's too broad (`quakes=/*`) shows as the service's 401 body in place of the gateway's: the browser test checks it, with `/quakes` among the paths.
- **`/recent`, not `/quakes`.** ADR 0020 names paths for what each returns: `/published` and `/all` say which of the service's pages. `/recent` says which quakes, the last 30 days kept, and reads clearer through the gateway, `/api/quakes/recent`, with no repeat of the service's name, as ADR 0020 rejected for `/api/pages/pages/{slug}`. Slice 3's route for a place follows it: `/places/{id}/recent`, the recent quakes near that place. *Considered:* `/quakes`, the collection's own name, which would read `/api/quakes/quakes` through the gateway, and `/places/{id}/quakes` in slice 3.
- **No token check in this slice.** Nothing served needs one. Slice 3 brings ADR 0007's check with its own tests; an unused module would fail clippy's `-D warnings`.
- *Known until slice 3:* a signed-in request to a non-public quakes path asks Keycloak for a token for audience `quakes`, which no client offers yet. The gateway then answers its own error (expected 503, "sign-in is unavailable"; not checked) in place of the service's 401. The browser test checks signed out only.

**2. The schema: `svc_quakes`, with two tables. The runtime user gets object grants alone.**

| Table | Holds |
|---|---|
| `quakes` | One row per USGS event: `id` (USGS's, `varchar2(64 char)` primary key, checked against the contract's pattern), `time_ms` and `updated_ms` (`number(15)`), `mag` (`binary_double`, −2 to 10, nullable), `mag_type`, `place`, `lon`, `lat`, `depth_km` (`binary_double`, range-checked), `url`. Index `(time_ms, id)` for the list and its cursor. `binary_double` holds the feed's doubles bit for bit (tested) |
| `feed_state` | One row per source, `usgs` (inserted by the migration): `checked_ms`, `fetched_ms`, `generated_ms`, `last_modified`, `etag`, `failures`, `invalid`, `last_error` (ADR 0021's fields; `invalid` is new, below) |

- **Users** (`migrations/_admin/039` to `043`): the owner `SVC_QUAKES` (profile `svc_owner`), and the runtime user `SVC_QUAKES_APP`, profile **`svc_app_3`**, a new profile: 3 sessions, 2 for requests and 1 for the job (ADR 0010).
- **Grants:** `select, insert, update, delete` on `quakes`; `select, update` on `feed_state`. Only `create session` otherwise. **No schema privilege** (#224): a `select any table on schema` would reach `schema_migrations` and every later table. The runtime user can't add or remove a source, read the migration history, or run DDL (tested).
- **`invalid`:** the runs in a row whose body failed validation (not JSON, past the 5 MiB cap, or against `feed.schema.json`). A network failure, a 5xx or a 429 counts in `failures` alone. A good fetch or a 304 sets both to 0.
- **Rows are kept 30 days** (`KEEP_DAYS`), deleted in the good fetch's transaction, never after a failure.

**3. The staleness alarm reads the service, through the hourly outside check.** `deploy/deployer/backup-age.sh`, already hourly on the VM, runs `docker exec <quakes> /quakes feed-status` (within `timeout 30`). The service answers from memory over its loopback listener (`127.0.0.1:8081/feed`): the feed's state as the job last read or wrote it. It prints `AGE_HOURS INVALID_RUNS`, `0.3 0`, where the age is now less `checked_ms`, or less the service's start before any good fetch. The check posts `quakes_age_hours` and `quakes_invalid_runs` (source `backup-check`), and `infra/alerts.tf` holds three alarms:

| Alarm | Query | Fires |
|---|---|---|
| `quakes_stale` | `quakes_age_hours[2h].max() > 2` | 2 to 3 hours after the last good run |
| `quakes_invalid` | `quakes_invalid_runs[2h].max() > 2` | The third bad body in a row, 35 to 95 minutes after the first |
| `quakes_silent` | `quakes_age_hours[2h].groupBy(source).absent(3d)`, pending 1 hour | About 3 hours after the last post |

- **No container, or no answer, posts nothing,** so a deploy's restart never fires an alarm; `quakes_silent` covers a service that stays down.
- **Why the service, through `docker exec`:**
  - it costs no database session (the runtime user's cap is 3, all spoken for) and needs no credential on the VM;
  - the check already runs hourly with the instance principal, posts to Monitoring and is tested with stand-ins (ADR 0009's pattern for the backups' age);
  - the state it reads is the database's row as of the job's last run, the same row reads return as `as_of`.
- *Rejected:*
  - **the service posting its own metrics:** containers can't reach the instance principal (the metadata endpoint is blocked to them), and it would need a key;
  - **the check reading the database:** a session from a cap with none to spare, and a credential on the VM;
  - **failures in the public contract:** `as_of` is public; how often USGS fails isn't the page's concern.
- **The lottery calculator's check is the same** (revision 2026-12-22, ADR 0025), from its slice 3: `docker exec <lottery> python -P -m lottery feed-status` prints `FEED AGE_HOURS STOPPED`, its switch first, and from its slice 4 `UNMATCHED` too (revision 2026-12-31, ADR 0025), for its stale, stopped, unmatched and silent alarms.
- *Not established:* whether `absent()` fires on a metric never posted. Until the first post, assume `quakes_silent` doesn't; after the first deploy, check that both metrics have points in Metrics Explorer.

**4. The fetch follows ADR 0021 as written.** One addition: `If-None-Match` from a stored `ETag`, beside `If-Modified-Since` (USGS sends no ETag today; the stand-in neither).

**5. Only production fetches USGS,** through `quakes-egress`, the service's own proxy, which passes on that one feed and nothing else (ADR 0021, "Egress"; revision 2027-01-01, #201). `FEED_URL` has no default, and names the proxy everywhere. In the local stack and CI the proxy asks `quakes-feed`, a stand-in serving a recorded day with its times moved to now (`tools/fixtures/quakes_feed.py`, held by no release), and the tests run stubs of their own.

**6. Logging:** one JSON object a line, `{"time","level","msg",…}`, as whoami and pages write. The probe listener logs nothing.

**7. The contract's one integer, `limit`, is at most 500,** within ADR 0008's rule 6. Times are RFC 3339 strings, and the cursor is a string.

## Revisions to other ADRs

- **ADR 0002:** the Rust row's pin moves to `=26.0.0-beta.7`. The service uses `set_credentials()`; its timestamps are integers in milliseconds, so the `Result`-returning constructors aren't used; jiff parses RFC 3339 query values. Its pool's settings are beta.6's.
- **ADR 0006, item 4, and ADR 0020, decision 1:** `SERVICES` gains `quakes=quakes@http://quakes:8080`, and `PUBLIC_READS` gains `quakes=/recent`, in both compose files.
- **ADR 0009:** the restore drill also signs in as the copy's `SVC_QUAKES_APP`, reads `quakes` and `feed_state`, and updates `feed_state` within a rolled-back transaction; and checks that its object grants match the backup's fingerprint. The fingerprint covers the new schema with no change: it takes every `SVC_%` schema, its users, their grants and object grants (`_admin/038`). A drill on a dump taken before the first deploy finds no `SVC_QUAKES`, and fails its final "nothing to apply" check, as the first drill after pages' deploy would have; the drill runs on the 2nd, so a deploy after the 2nd's nightly dump is in time.
- **ADR 0010:** the budget gains quake watch's 3 sessions: whoami 2, pages 2, quakes 3, so 7 of 22. Measured with the job writing beside the readers: below.

## Evidence

- **Sessions, measured** (tests/db.rs, Oracle Free, the runtime user capped at 3 by `svc_app_3`, 8 readers with no pause and the job writing 500 rows every 2 s, `v$session` counted every 0.2 s): **peak 3 sessions** in each of four runs of 30 s. Three ran on a quiet host (44, 49 and 56 samples): 4,156, 10,588 and 4,756 reads, none failed, p95 under 160 ms, and the job never failed. The fourth ran alongside the full browser stack under the mutations, and refused 6 reads past their 5 s wait: the cap held, and the busy answer is the designed 503.
- **The pool:** no session at start; none once idle (the reaper at 2 s in the test closed the pool 2.9 to 7.1 s after the last use, in the three quiet runs), and a new pool on the next call; 3 at most with 4 requests and the job, the two past their wait refused as busy; a pool set to 5 refused by the profile (`ORA-02391`, retried, then given up); a wrong password not retried (`ORA-01017`).
- **The fetch, against stubs:** each ADR 0021 rule, and each kind of broken body refused whole with nothing written; a body the schema refuses but the table would take (a Polygon) wrote nothing and deleted nothing; a 503 then left `invalid` as it was; the next good fetch deleted the 40-day-old row.
- **Mutations, each caught:** writing before validation (2 unit tests); cleanup after a failed fetch (the database test: 50 rows where 51 were kept); a schema-wide grant (apply-check's backup check, 2 failures); no runtime schema check (`refused_queries`); the job allowed to overlap (7 runs at once where 1 was allowed); the reaper off (a session still open once idle); and `PUBLIC_READS quakes=/*` (the browser test: the service's 401 body where the gateway's was expected).

## Consequences

- A Rust service's runtime user has object grants alone; so should the next.
- `backup-age.sh` now also checks a service's data, not only backups; its name stays for now.
- Slice 3 adds the token check, places and `/places/{id}/recent`, and the Keycloak client for audience `quakes`.

## Open

- `absent()` on a metric never posted (above), which also settles `infra/README.md`'s claim about `Sessions`.
- The migration runner substitutes passwords into `identified by "…"` as they are, so a value with `"` would break `create user` (#242). *Done (2026-12-20, #242):* before any SQL, the runner refuses a password that isn't printable ASCII but `"` and `'`, or is over 1024 bytes (`tools/migrate/README.md`).
