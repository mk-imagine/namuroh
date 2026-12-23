# Python service (spike, throwaway)

> **Archived.** This spike's code is under the tag `archive/spike-py-service` (`git checkout archive/spike-py-service`), and isn't reused in v2. The Run steps below need that checkout.

Python's first service, Stage 4's lottery calculator (#201), needs what the TypeScript and Rust spikes settled for theirs: an HTTP server, request checks against the contract (ADR 0008), the token check (ADR 0007), a pool within its cap (ADR 0010), and an image that runs the way the platform runs services. This spike serves a placeholder slice two ways, against Oracle Free, and measures both. It's a proof, not the lottery: the lottery's rules and data are researched separately, and the slice's games are stand-ins.

**Status (2026-12-20):** done, locally, on namurim (Linux arm64, 4 CPUs, rootless Docker 29.10.1, Compose 5.8.1). Both candidates pass the conformance suite (97 passed, 4 skipped as not applicable, no token in their logs), as a non-root user with a read-only root filesystem and every capability dropped. Both pools hand idle sessions back 62–78 s after the last request.

**Question:** which HTTP layer does a Python service use, how does it check requests against the contract, and what does it cost in image size, memory, startup and dependencies?

**Short answer:**
- **Starlette on uvicorn (B), with the async pool.** Both candidates pass the same 97 checks, and B's costs are small: 6 more packages, 4.8 MB more files, 5 MiB more memory, 68 ms longer to start, and about 17% fewer requests a second at the cap of 3, which leaves both far above the lottery's needs. What decides it is the HTTP layer. Writes through the gateway arrive chunked, which `http.server` can't read, and its answers waited 40 ms each on Nagle's algorithm. A needed its own code for both, and the conformance suite showed neither. uvicorn handles both, and Python's documentation says `http.server` isn't for production.
- **Check requests with jsonschema-rs against `contract.json`, after msgspec's parser,** as TypeScript and Rust check theirs. The generated msgspec types alone got 3 of 36 hostile bodies wrong, among them a pattern's value ending in a newline, which Python's `re`, Python's `jsonschema` and Oracle's `regexp_like` all accept.
- **ADR 0010's pool works as measured in #193,** sync or async: at the cap under load, idle sessions handed back 62–78 s after the last request, and waiters served in turn.
- **The image runs read-only and non-root with no tmpfs,** once Python's standard library is compiled in the build: the base image ships it without bytecode, which made each start take about twice as long, and each health check 3 times as long.

## Candidates

Contract-first is fixed (ADR 0008: JSON Schema is the source), so frameworks that generate OpenAPI from code, FastAPI among them, aren't candidates. The two candidates share everything but the HTTP layer:

| | A: `http.server` | B: Starlette on uvicorn |
|---|---|---|
| HTTP | Python's own `ThreadingHTTPServer`, a thread per connection | uvicorn 0.58.0, HTTP parsed by h11 0.16.0; asyncio |
| Routes | by hand (`App.route`) | Starlette 1.11.2 `Route`s, with path parameters and HEAD for each GET |
| Pool | `oracledb.create_pool` | `oracledb.create_pool_async`, the same settings |
| A signed-in route gets the user | `uid = self.checker.check(h.headers.get("Authorization"))` | `@signed_in` passes `uid` to the handler |
| Its own code | `server_stdlib.py`, 162 lines without blanks or comments | `server_starlette.py`, 138, with the spike's event-loop watch |
| Runtime packages | 8 distributions, 44.3 MB | 14, 49.2 MB: those 8, plus starlette, uvicorn, h11, anyio, idna and click |

Shared, in `pyspike/` (lines without blanks or comments, docstrings counted):
- `check.py` (111): request checks against `contract.json`;
- `token.py` (126): ADR 0007's check, PyJWT with a key cache of our own;
- `db.py` (137): both pools, the retry, the SQL;
- `config.py` (64), `log.py` (19), `liveness.py` (29), `healthcheck.py` (16): quake watch's conventions, in Python;
- `contract.py` (62): generated with ADR 0008's settings, and regenerated in every build.

**Pinned:**

| What | Version |
|---|---|
| Python | `python:3.15-slim-trixie@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d` (3.15.3), the migration runner's |
| Oracle Free | the stack's, `gvenzl/oracle-free:23.26.4-slim-faststart`, pinned by digest in `compose.yaml` |
| Both candidates | oracledb 26.2.0 (thin), PyJWT 2.15.1, cryptography 51.0.1 (with cffi 2.1.1 and pycparser 3.12), jsonschema-rs 0.67.0, msgspec 0.23.0, typing-extensions 4.16.0 |
| B only | starlette 1.11.2, uvicorn 0.58.0, h11 0.16.0, anyio 4.16.0, idna 3.22, click 8.5.1 |
| Types | datamodel-code-generator 0.111.0 with its formatters, `gen/requirements.txt` |

Every package is installed with `--require-hashes` from a pip-compile lock (`requirements-*.txt`).

## The slice

`contract/contract.json` and `contract/openapi.yaml`, in the shape a lottery contract might take, but placeholders:

| Operation | Who | What it exercises |
|---|---|---|
| `GET /games?limit&max_price` | anyone (`security: []`) | an integer and a number in the query |
| `GET /games/{game_id}` | anyone | a path parameter with a pattern; 404 for no such game |
| `GET /picks` | signed in | the user's own rows, by `namuroh_uid`, newest first |
| `POST /picks` | signed in | a body with a pattern, an integer range and a number range; 201 |

The migrations follow quake watch's. `migrations/_admin/900`–`903` create `svc_pyspike` and `svc_pyspike_app`, the runtime user, on profile `svc_app_3`, the lottery's planned cap. `migrations/svc_pyspike/001`–`006` create the tables, three games, an index and the grants, table by table (#224). `env.sh` copies the repository's migrations, adds these, and hands the copy to Compose's `migrate`, with both passwords as files (`MIG_SVC_PYSPIKE_PASSWORD_FILE`, `MIG_SVC_PYSPIKE_APP_PASSWORD_FILE`).

## Results

### Conformance

`run-conformance.sh` runs the suite from `tools/conformance/` against one candidate, with the spike's Compose file, then checks the service's log for the tokens the suite sent (ADR 0007, item 12):

| Run | Passed | Skipped | Failed | Log |
|---|---|---|---|---|
| A | 97 | 4 | 0 | none of the 68 tokens sent |
| B | 97 | 4 | 0 | none of the 68 |
| A with the schema check off (`SKIP_SCHEMA_CHECK=1`: the generated msgspec types alone) | 97 | 4 | 0 | none of the 68 |

The 97: 47 token checks (`test_auth.py`), 27 bodies, 16 queries, 5 public reads and 2 responses. The 4 skips have nothing to test: 3 conditional-write checks (the slice has no `If-Match`), and 1 check for query parameters without an example (each of the slice's has one). All three were run again on the final images, after the changes below (A's buffered answers, the socket health check, the compiled standard library, B's event-loop watch): the same 97 each, with none of the 68 tokens logged.

**The mutation passes too.** The suite sends nothing the generated types get wrong, but they do get some things wrong (next section): a pattern's value ending in a newline, an integer written `5.0`. The suite could gain both.

### Request checks

`check.py` follows TypeScript's rule 3 and Rust's rule 4 (ADR 0008):
- **bodies:** at most 64 KiB, then msgspec's JSON parser (`msgspec.json.decode`), which refuses `NaN`, `Infinity`, `1e400` and lone surrogates. `null` is refused by name. Then jsonschema-rs (draft 2020-12, formats checked) checks the body against its shape in `contract.json`, compiled once at start, and `msgspec.convert` gives it the generated type;
- **queries:** each declared parameter read as its schema's type, numbers by the JSON grammar; a parameter given twice is refused, and undeclared ones are ignored; then the object is checked like a body;
- **path parameters:** checked against their schema.

`check/hostile.py` (offline) runs 36 bodies and 19 queries four ways, each against what the contract means: JSON Schema 2020-12 with ECMA-262 patterns, as Ajv and the Rust crate read them, and ADR 0008's refusals.

| Way | Bodies wrong | Queries wrong |
|---|---|---|
| The spike: msgspec's parser, jsonschema-rs, `msgspec.convert` | 0 of 36 | 0 of 19 |
| The generated types alone (`msgspec.json.decode(raw, type=NewPick)`: ADR 0008's "Python checks what it decodes (msgspec)") | 3: refused `quantity` written `5.0` or `1e0` (integers in JSON Schema), accepted `game_id` `"game-a\n"` | 2: refused `limit=10.0` and `limit=1e1` |
| msgspec's parser, then Python's `jsonschema` 4.26.0 (the suite's own validator) | 1: accepted `"game-a\n"` | 0 |
| `json.loads`, then Python's `jsonschema`; queries by `parse_qs` and `int()` or `float()` | 4: `"game-a\n"`, a lone surrogate in a value and in a key, `NaN` | 8: accepted `+5`, ` 5`, `5_0`, `NaN`, an Arabic-Indic digit, `limit` given twice; refused `10.0`, `1e1` |

- **`"game-a\n"`:** Python's `re`, which msgspec and Python's `jsonschema` use for `pattern`, lets `$` match before a final newline. jsonschema-rs reads patterns as ECMA-262 does, as the contract means. The database wouldn't catch it either: Oracle's `regexp_like` matches `'game-a' || chr(10)` against `^[a-z0-9-]{1,32}$` too (`measure/regexp.py`), though not `chr(13) || chr(10)`.
- **`5.0`:** JSON Schema counts it as an integer, and msgspec's strict types refuse it. The spike converts with `strict=False` only after the schema has passed the value.
- **`NaN` and lone surrogates:** `json.loads` accepts both. Oracle stores U+FFFD in place of a lone surrogate (ADR 0008).

So the spike parses with msgspec and checks with jsonschema-rs, the Python bindings from the project behind the Rust `jsonschema` crate that quake watch checks with.

### The token check

PyJWT checks the signature and claims: `algorithms=["RS256"]`, `issuer`, `audience`, `require=["exp", "iss", "aud"]`, 5 s of leeway. Each key from the key set is handed over as the RSA key itself (`PyJWK(…, algorithm="RS256").key`); `PyJWKClient` isn't used (ADR 0007). The key cache is the spike's own (`token.Keys`), as the TypeScript and Rust services hold theirs. `check/keys.py` (offline, a local key server that counts fetches) passes 7 of 7:

| Case | Result |
|---|---|
| A known key | accepted; 1 fetch, at start |
| A key published just after the start's fetch | accepted at once (2–7 ms), 1 fetch: the unknown key ID's refresh is counted apart from the timer's |
| 50 unknown key IDs | 1 fetch |
| The issuer down | known keys still accepted, with no fetch per request |
| The 15-minute timer's fetch fails | the old keys kept |
| The issuer slow (5 s) | refused at 2.00 s |
| Another unknown key ID within the minute | refused in 0.1 ms, with no fetch |

### How a request learns the user

Only from its token. The gateway exchanges the user's token for one whose audience is the service alone, and forwards it as `Authorization: Bearer` (ADR 0006). Declared public reads arrive with no token (ADR 0020). Once ADR 0007's checks pass, the user is the token's `namuroh_uid`, and nothing else in a request names the user.
- **A:** each signed-in route calls `checker.check(...)`, which returns the ID or raises `Refused` (401 with `WWW-Authenticate: Bearer`, or 403), answered in one place.
- **B:** the `@signed_in` decorator runs the same check and passes the ID to the handler. An unknown key ID's refresh runs on a thread (`asyncio.to_thread`), so the event loop never waits on the issuer. Starlette's own `AuthenticationMiddleware` would set `request.user` instead, but it refuses in plain text, without `WWW-Authenticate` or the contract's error shape, and has no 403 apart from `requires()`.
- **In both,** a route without the check is public, and an unknown path is 401, as in quake watch (in B, through Starlette's 404 and 405 handlers).

### Writes arrive chunked

The gateway forwards each request body as a stream (`reqwest::Body::wrap_stream`, `services/gateway/src/web.rs`, line 636), so a write reaches the service with `Transfer-Encoding: chunked` and no `Content-Length`. `http.server` reads no body itself and has no chunked decoding, so A decodes it in its own `read_body`, 37 lines with the cap and trailers. Read by `Content-Length` alone, the usual way with `http.server`, every write through the gateway would arrive empty (from reading the code; not run through the gateway). uvicorn decodes chunked bodies itself.

The conformance suite sends `Content-Length`, so it can't see this. `measure/chunked.py` sends `POST /picks` chunked: one chunk 201, two chunks 201, over the cap 400, for both candidates.

### Read-only and non-root

Every run used `read_only: true`, `cap_drop: [ALL]` and `no-new-privileges`, as user 10001, with no tmpfs. All bytecode, the standard library's included, is compiled at build (`compileall`, below), `PYTHONDONTWRITEBYTECODE=1` stops Python from trying to write any, and neither thin mode nor uvicorn writes files. A Python service can meet #251 from the start.

### Image

The final images, with the standard library compiled (below):

| | A | B |
|---|---|---|
| Files (`du -sxb /` in the image) | 210.0 MB | 214.8 MB |
| Of which the base image | 144.9 MB | 144.9 MB |
| Of which the standard library's bytecode | 20.7 MB | 20.7 MB |
| Of which the runtime packages | 44.3 MB, 8 distributions | 49.2 MB, 14 |
| Gzipped (`docker save`), about what a pull moves | 77.7 MB | 79.2 MB |
| As `docker image inspect` gives it here | 347.8 MB | 355.2 MB |

`docker image inspect` counts more than the files with this machine's containerd image store, so the first and the gzipped rows compare better. Before the bytecode, A was 189.3 MB of files, 69.9 MB gzipped (316.1 MB by `docker image inspect`, the figure `measure.sh` first printed), and B 323.5 MB by the same figure.

The largest packages are shared: cryptography 16.3 MB, jsonschema-rs 14.6 MB, oracledb 9.6 MB. B's six add 4.9 MB, anyio the largest of them (1.7 MB). The base image's pip (12.6 MB with its bytecode) stays in both images, unused. For comparison, quake watch's image is 69.8 MB (Rust on distroless) and the TypeScript spike's 404 MB, each by `docker image inspect`.

### Startup

**The base image ships Python's standard library without bytecode** (no `.pyc` file under `/usr/local/lib/python3.15`), and a read-only image with `PYTHONDONTWRITEBYTECODE` can't cache any. So every start compiled each standard module it imported, health checks included. The packages were compiled when pip installed them, and the service's code by `compileall` in the build. `python -m compileall /usr/local/lib/python3.15` in the runtime stage fixes it, for 20.7 MB of files (7.8 MB gzipped):

| Imports alone, in the image (median of 3) | As shipped | Compiled |
|---|---|---|
| A, `import pyspike.server_stdlib` | 0.80 s | 0.27 s |
| B, `import pyspike.server_starlette` | 0.92 s | 0.31 s |

As shipped, the largest imports were oracledb's (0.26 s) and asyncio's (0.18–0.39 s, which oracledb imports in both), `http.server` (0.19 s) in A and uvicorn (0.31 s) in B.

**Cold starts** (`measure-paired.sh`, from the container's start to its first answer, a 400 from the ID check with no database, and to its first 200 from `GET /games`, which opens its first session), median of 3:

| | A | B |
|---|---|---|
| As shipped | 1,059 / 1,111 ms | 1,230 / 1,273 ms |
| Compiled, the final images | **550 / 594 ms** | **618 / 658 ms** |

A start fetches the token keys and opens no session (`min=0`), so the first `GET /games` adds the first session, 40–44 ms against the local database.

### Memory and a short load

`measure-paired.sh` runs A and B in turns, three rounds each, on one database at the cap of 3, so both see the same machine. The load: 8 workers for 30 s, each its own user on one keep-alive connection, in turn `GET /games?limit=10`, `GET /picks` and `POST /picks`. Memory is the service process's own (`/proc/1/status`): RssAnon, its private memory, and VmRSS, with the shared libraries, sampled every 0.5 s during the load. The final images, three rounds each (load average 1.4–2.9 on 4 CPUs):

| | A | B |
|---|---|---|
| Idle, private (RssAnon) | **27.8 MiB** | **32.8 MiB** |
| Idle, resident (VmRSS) | 59.1 MiB | 64.1 MiB |
| Under the load, peak private | 29.7–29.9 MiB | 34.9–39.3 MiB |
| Under the load, peak resident | 61.2–61.4 MiB | 66.5–70.9 MiB |
| Requests a second | **811, 811, 816** | **671, 657, 679** |
| Latency p50 / p95 | 9.1 / 12.9–13.1 ms | 11.0–11.4 / 14.1–14.5 ms |
| 503s | 0 | 0 |

- **A serves about 20% more requests a second.** The 3 sessions bound both, and B spends more of each request in Python (Starlette, asyncio). Either is far beyond what the lottery will see. The slowest request in each run, 0.5–1.1 s, came in the first second, while the pool opened its second and third sessions.
- **B holds about 5 MiB more**, idle or busy.
- Docker's own figure (`docker stats`) counts the container, the health checks' interpreters included: idle 29.4–29.7 MiB (A) and 34.9–35.0 MiB (B), peaks 32.6–32.9 and 37.7–42.2 MiB.

**A's answers waited about 40 ms each at first.** `http.server` writes the headers and the body as two sends, unbuffered, with Nagle's algorithm on, so each body waited for the client's delayed ACK. In the first paired run A answered at p50 43 ms, 204–240 requests a second, where B answered at 12–14 ms. Two settings fixed it (`wbufsize = -1`, one send per answer, and `disable_nagle_algorithm = True`) and brought A to 9 ms. asyncio sets `TCP_NODELAY` on its own connections, so uvicorn needed nothing. The conformance suite checks answers, not their timing, so it passed A either way.

**On a busy machine, both candidates answered some requests 503, and the database's commits were why.** While other stacks' databases started on the same machine (load average 4–8), Oracle Free's redo writes stalled: in the database of A's busy run, 15 commits waited over 2 s, 8 of them 4–8 s (`v$event_histogram`, `log file sync`). With all 3 sessions held by stalled commits, all 8 workers' requests finished together several seconds late (`load.py`'s `slow` list), and those that had waited 5 s for a session got 503 (`DPY-4005`), as the pool's wait is meant to. B had 3–9 in three such runs of 3,700–7,400 requests, and A, after its fix, 11 of 4,432 in one. Before the fix A had none in its busy runs, likely because its requests spent most of their time in that 40 ms wait, holding no session. `SYSTEM`'s session counter, which doesn't commit, never paused over 0.6 s through the stalls. On a quieter machine neither had any: in the final runs, 44,775 commits waited 1.1 ms on average, none over 256 ms, and B's event-loop watch (`watch_loop`, which logs a wake over 0.5 s late) logged nothing.

### The pool's sessions

Counted as #193 counted them (`measure.sh`, `measure/sessions.py`): a separate connection as `SYSTEM` reads `count(*)` from `v$session` for the runtime user, every 0.2 s during the load and every 5 s while idle. The pools: `min=0, max=3, increment=1, timeout=60`, TIMEDWAIT with a 5 s wait. The load: 8 workers for 30 s; then 150 s untouched; one request; 150 s more. Two runs each:

| | Load (8 workers, cap 3) | Idle after the load | One request, then |
|---|---|---|---|
| A (`create_pool`), run 1 | peak 3 | 3, then 0 at 73 s | not counted long enough* |
| A, run 2 | peak 3 | 3, then 0 at 68 s | 1, then 0 at 65 s |
| B (`create_pool_async`), run 1 | peak 3 | 3, then 0 at 68 s | 1, then 0 at 62 s |
| B, run 2 | peak 3 | 3, then 0 at 78 s | 1, then 0 at 65 s |

\* Run 1's counter had a fixed length, and slow container starts on the busy machine cut its last phase to 29 s; `measure.sh` now times each phase's counter from that phase.

So both pools stay at the cap under load and hand idle sessions back on their own, between 1 and 2 times the timeout after the last use, as #193 found. The async pool behaves as the sync one does. The request after 150 s idle took about 230 ms in both: it opened a new session.

**The pools alone** (`measure/fairness.py`, no HTTP): 8 callers in a loop, each taking a session, a 20 ms call in the database, and handing it back, for 20 s at the cap of 3. Both serve waiters in turn (the first of three runs; the other two alike):

| | Calls | Timeouts | Wait for a session, p50 / p95 / max | Calls per caller |
|---|---|---|---|---|
| `create_pool`, 8 threads | 2,783 | 0 | 41.7 / 43.4 / 235 ms | 345–349 |
| `create_pool_async`, 8 tasks | 2,829 | 0 | 41.8 / 42.6 / 121 ms | 353–354 |

### The health check

Compose runs `python -P -m pyspike.healthcheck` every 2 s, as it runs quake watch's binary with `healthcheck`, so each check starts a Python interpreter, in the service's container and its memory limit. Timed in the image against the loopback probe, median of 10:

| Check | The base image's standard library as shipped | Compiled in the image |
|---|---|---|
| `urllib.request` | 302 ms | 85 ms |
| A bare socket (`pyspike/healthcheck.py`) | 115 ms, 24.7 MB peak | 33 ms, 20.4 MB peak |
| `python -c pass` | 21 ms | 16 ms |

The spike's check uses a bare socket, and reads the answer to its end (until it did, the probe sometimes logged a reset connection). So a Python service's health check takes about 33 ms of an interpreter starting every 2 s (under 2% of one CPU), and a brief 20 MB in its container. A longer interval would cost less; quake watch's binary costs next to nothing.

### Dependencies and their upkeep

Latest releases from PyPI, and advisories published in the past year from GitHub's advisory database, both read 2026-12-20:

| Package | Pinned, also the latest | Its release | Releases in a year | Advisories in a year |
|---|---|---|---|---|
| oracledb | 26.2.0 | 2026-11-24 | 8 | 0 |
| PyJWT | 2.15.1 | 2026-09-28 | 7 | 21, all fixed by 2.14.0 |
| cryptography | 51.0.1 | 2026-12-04 | 13 | 7, all fixed before 50.0.0 |
| cffi | 2.1.1 | 2026-08-03 | 2 | 0 |
| pycparser | 3.12 | 2026-10-22 | 4 | 0 |
| typing-extensions | 4.16.0 | 2026-07-02 | 3 | 0 |
| jsonschema-rs | 0.67.0 | 2026-12-20 | 78 | 0 |
| msgspec | 0.23.0 | 2026-11-28 | 4 | 0 |
| starlette (B) | 1.11.2 | 2026-12-19 | 23 | 5, all fixed by 1.3.1 |
| uvicorn (B) | 0.58.0 | 2026-12-16 | 26 | 0 |
| h11 (B) | 0.16.0 | 2025-04-24 | 0 | 0; 0.16.0 fixed CVE-2025-43859, malformed chunked bodies accepted |
| anyio (B) | 4.16.0 | 2026-11-01 | 8 | 3, all fixed by 4.14.2 |
| idna (B) | 3.22 | 2026-12-10 | 11 | 1, fixed in 3.15 |
| click (B) | 8.5.1 | 2026-11-06 | 7 | 0 |

- **No pinned version has an open advisory.**
- **Release counts mostly don't become PRs:** Dependabot sends each ecosystem's minor and patch updates as one PR a month (ADR 0016). But jsonschema-rs is 0.x, where a minor release may break, and a break reverts the whole group.
- **PyJWT's 21:** most are in `PyJWK`, `PyJWKClient` and HMAC keys, which the spike doesn't use, but some are in `jwt.decode` itself (a deeply nested header's `RecursionError`, unknown `crit` headers). Keeping it current matters.
- **B's six:** Starlette's 5 include two that poison `request.url` (CVE-2026-48710, CVE-2026-54282). The spike reads the query from `scope["query_string"]` and the path from the router, never `request.url`. h11 has had no release in 20 months; its last one fixed a chunked-body flaw.
- **Python's own `http.server`** is outside this database: it ships with Python, so it updates with the base image. Python's documentation: "`http.server` is not recommended for production. It only implements basic security checks."

## Recommendation

**Build the lottery on Starlette and uvicorn (B), with async handlers and `create_pool_async`, and this spike's shared parts as Python's helper package.**

| Judged on | A: `http.server` | B: Starlette on uvicorn |
|---|---|---|
| Conformance | 97 passed, 4 skipped, no token logged | the same |
| Image (files / gzipped) | 210.0 / 77.7 MB | 214.8 / 79.2 MB |
| Memory, idle / peak under load (private) | 27.8 / 29.9 MiB | 32.8 / 39.3 MiB |
| Cold start to first answer | 550 ms | 618 ms |
| Requests a second at the cap of 3 | 811–816 | 657–679 |
| Runtime packages | 8, no advisory open; 28 published in a year, in PyJWT and cryptography | 14, no advisory open; B's six had 9 published in a year |
| How a request learns the user | `checker.check(...)` in each signed-in route | `@signed_in` passes it to the handler |
| HTTP the service must own | chunked bodies, the body cap, HEAD, the backlog, timeouts, buffering and `TCP_NODELAY` | the body cap |

- **The numbers are close, and A leads on most of them,** by margins the lottery won't feel. The shared code (checks, token, pool, logs, health) is the same in both, so the choice is the HTTP layer alone.
- **The HTTP layer is where A went wrong twice,** each time invisibly to the conformance suite: every write through the gateway arrives chunked, which `http.server` can't read, and every answer waited 40 ms on Nagle's algorithm. Both took reading the gateway's code or measuring to find, and both are fixed in A only by code of its own. Python's documentation calls `http.server` "not recommended for production". uvicorn, with h11's parser, handles both, and B's code is shorter.
- **B's costs:** six packages to keep current, Starlette and uvicorn releasing about twice a month (one grouped Dependabot PR a month, ADR 0016), and asyncio's discipline: nothing blocking on the event loop.
- **A remains the fallback** if the ADR weighs the fewest packages above that: with the spike's `read_body` and its two socket settings it served everything here.

Not measured here, and between the two: uvicorn with a bare ASGI app and no Starlette (3 packages, not 6, with routing by hand as in A), or B with plain `def` handlers, which Starlette runs on a thread pool, and the sync pool.

## What the ADR must decide

1. **The HTTP layer:** Starlette on uvicorn (B), with async handlers and `create_pool_async`; or `http.server` (A), owning the HTTP it leaves out. If B: nothing blocking on the event loop (the key refresh already runs on a thread), and whether the lottery's math, light as it is, stays on the loop.
2. **Python's request checks, as a rule beside TypeScript's 3 and Rust's 4:** msgspec's parser, `null` refused, jsonschema-rs against `contract.json` at runtime, then `msgspec.convert(strict=False)`; queries read by the JSON grammar, a parameter given twice refused, undeclared ones ignored. ADR 0008's line "Python checks what it decodes (msgspec)" changes, and its runtime dependencies for Python gain jsonschema-rs, as Rust's gained the `jsonschema` crate.
3. **Python's helper package** (ADR 0008's one per language), shared by the lottery and Stage 5's accounts: `check.py`, `token.py`, `log.py`, `config.py`, `liveness.py`, `healthcheck.py` and the pool's retry. Where it lives, and its unit tests (the spike's `check/` would become them).
4. **The image:** `python:3.15-slim-trixie` by digest; packages from a pip-compile lock with hashes, into their own folder; the standard library compiled in the build; user 10001; `python -P`; `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges`, no tmpfs. Whether pip stays in it.
5. **The health check's interval** for a Python service, at about 33 ms of an interpreter starting each time.
6. **uvicorn's own log lines** (B): its loggers given the service's JSON lines, or left to Python's last-resort handler, as here.
7. **The conformance suite's additions:** a write sent chunked, as the gateway sends it; a pattern's value ending in a newline; an integer written `5.0`; `NaN`. Each of these got one of the Python readers here wrong, and the suite would pass it.
8. **The repository's places for the service** (the lottery's are new; this spike touched none): `contracts/lottery/`, `services/lottery/` with its `requirements.in` listed in `.github/dependabot.yml` (ADR 0016's check), an entry in `tools/release/images.json` with `contract=contracts/lottery`, both compose files, `svc_lottery` and `svc_lottery_app` on profile `svc_app_3` with `MIG_SVC_LOTTERY_PASSWORD_FILE` and `MIG_SVC_LOTTERY_APP_PASSWORD_FILE` for `migrate`, and the public reads in `PUBLIC_READS`.

## Open questions and what's unverified

- **TLS to Autonomous Database** from this image, in thin mode: every run here was plain TCP to Oracle Free.
- **Real tokens:** only the suite's stand-in issuer signed tokens here. The TypeScript spike's `keycloak-check.sh` (real Keycloak, the gateway's exchange) wasn't repeated.
- **Through the gateway, end to end:** chunked writes were sent by `measure/chunked.py` as the gateway's code sends them, not through the gateway itself.
- **The retry when the database is full:** `ORA-02391`, `DPY-4011` and `DPY-6005` are retried for about 3 s, then answered 503, as #193 measured those errors; that path wasn't run here.
- **The lottery's jobs** (the daily fetch, matching tickets after each draw): how a Python job runs (a second entrypoint in the same image, as quake watch's feed?), and its sessions within the cap of 3.
- **HTTP limits** on headers, slow clients and idle keep-alive connections, in either candidate: only the 30 s socket timeout (A) and uvicorn's defaults (B) are set. Behind the gateway these matter less, but weren't tested.
- **`%2F` in a path:** Starlette decodes the path before routing, so `/games/a%2Fb` is no route (401) in B, and 400 in A. Both refuse it; the suite doesn't send one.
- **uvicorn's own log lines:** with `log_config=None` they reach Python's last-resort handler, plain text on stderr, warnings and errors only. A JSON formatter for its loggers wasn't written.
- **Only arm64** was built and measured, on a shared machine.

## Run

Needs only Docker. Each script starts its own Compose project (the root `compose.yaml` with `conformance.yaml`) and removes it, its volumes and its images afterward.

```sh
spikes/py-service/run-conformance.sh stdlib                       # the suite against A, about 5 minutes from cold
spikes/py-service/run-conformance.sh starlette                    # against B
SKIP_SCHEMA_CHECK=1 spikes/py-service/run-conformance.sh stdlib   # the mutation: the generated types alone
spikes/py-service/measure.sh                 # image, starts, memory, load, the pool's sessions, chunked writes; about 16 minutes
spikes/py-service/measure-paired.sh          # starts, memory and load, A and B in turns, and the pools alone; about 8 minutes
docker build --target check --build-context contract=spikes/py-service/contract -t pyspike-check spikes/py-service
docker run --rm --network none pyspike-check /app/check/hostile.py   # hostile inputs, seconds
docker run --rm --network none pyspike-check /app/check/keys.py      # the key cache, about 20 seconds
```

**Generated types:** `docker build --target gen-out --build-context contract=spikes/py-service/contract -o spikes/py-service spikes/py-service` rewrites `pyspike/contract.py`. Images are always built from freshly generated types, never the committed copy. The contracts check passes with the spike laid out as a service (exit 0: valid, Ajv strict, images pinned, `contract.py` current):

```sh
T=$(mktemp -d) && mkdir -p "$T/contracts" "$T/services" && cp -R spikes/py-service/contract "$T/contracts/pyspike" &&
  cp -R spikes/py-service "$T/services/pyspike" && chmod -R a+rX "$T" &&
  CONTRACTS="$T/contracts" SERVICES="$T/services" tools/contracts/check.sh; rm -rf "$T"
```

**Locks:** in Docker, as `tools/conformance` makes its own, each in its folder (`gen/` and `check/` with `-o requirements.txt requirements.in`):

```sh
docker run --rm -v "$PWD/spikes/py-service:/w" -w /w \
  python:3.15-slim-trixie@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d sh -c 'pip install -q pip-tools &&
  pip-compile -q --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url -o requirements-stdlib.txt requirements-stdlib.in &&
  pip-compile -q --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url -o requirements-starlette.txt requirements-starlette.in'
```

## Layout

- `Dockerfile`: stages `gen` and `gen-out` (the types), `deps-stdlib` and `deps-starlette` (each candidate's packages, from hashes), `app` (the code with fresh types, compiled), `stdlib` (A, the default) and `starlette` (B), and `check` (the offline checks).
- `pyspike/`: the service. `server_stdlib.py` and `server_starlette.py` are the candidates; the rest is shared.
- `contract/`, `migrations/`: the slice.
- `check/`: `hostile.py` and `keys.py`, offline.
- `measure/`: what `measure.sh` and `measure-paired.sh` run in the check image: the load, the session counter, the cold-start poller, the chunked writes, the pools alone, the Oracle pattern check, the commits' redo waits, the report.
- `conformance.yaml`, `env.sh`, `run-conformance.sh`, `measure.sh`, `measure-paired.sh`: the runs.
