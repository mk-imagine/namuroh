# whoami

The skeleton's one service, in Go (#88): it shows the signed-in user and keeps their notes. Its API is `contracts/whoami/` (ADR 0008):

- `GET /me`: the token's `namuroh_uid` and groups.
- `GET /notes`: the user's newest notes first, at most 100; `{"notes": []}` when there are none.
- `POST /notes`: saves a note. A body of `null`, a missing or empty `text`, or one over 1,000 characters gets 400.

Every path, unknown ones included, is behind the token check (ADR 0007), so a caller without a valid token gets 401 and learns nothing about which paths exist. A database that can't give a session in time gets 503; any other database failure gets 500, and only the log sees the database's message.

## Files

- `main.go`, `handlers.go`, `store.go`, `db.go`: the service.
- `contract/`: the Go types generated from the contract, committed for editors and review. `tools/contracts/check.sh --write` regenerates them; builds generate their own.
- `internal/platform/`: the helper every Go service shares (#38). It moves to `libs/go/` once a second Go service needs it (ADR 0012).
- Its tables are in `migrations/svc_whoami/`, its users in `migrations/_admin/` (ADR 0003). The runtime user, `svc_whoami_app`, has object grants alone: `notes` to read and add to (`004`), so not the migration history and no later table (#224); `005` to `008` revoke the schema privileges `003` granted.

## Configuration

From the environment, besides the token check's four (below):

| Variable | Holds |
|---|---|
| `DB_DSN` | A full connect descriptor, `(description=...)`: plain TCP locally, TLS when it says `protocol=tcps` (ADR 0002) |
| `DB_USER`, `DB_PASSWORD` | The runtime user, `svc_whoami_app` (ADR 0002). `DB_PASSWORD_FILE` instead names a file holding the password, as production hands it over (ADR 0013) |
| `DB_SCHEMA` | The schema whose tables it uses, `svc_whoami` |
| `DB_POOL_MAX` | The pool's maximum, 2 by default. It must equal the runtime user's profile cap (`svc_app_2`) |

It listens on 8080. `/whoami healthcheck`, Compose's check, asks the liveness listener on `127.0.0.1:8081`, inside the container alone: 200 while the API's server listens, and no log line, as the pages service's does. It used to ask `/me` without a token and expect 401, which logged every probe as a refused request.

## The database pool (ADR 0010, #12, #62)

- Connections open when a request needs one, at most `DB_POOL_MAX`, and close after 60 s idle, so a quiet whoami holds no sessions.
- A request waits for a free connection when the pool is full, for up to 5 s, then gets 503.
- When the database refuses a new session, taking the connection is retried with backoff for up to 3 s, then the request gets 503. Statements are never retried, so nothing runs twice. At the profile cap, go-ora's error is `ORA-02391`. When the database is full, there is no Oracle error: the database resets the connection (`read: connection reset by peer`), and its listener then answers `ORA-12523` until a session is free. All three are tested and retried the same way.
- A wrong password (`ORA-01017`), a locked account (`ORA-28000`) or an expired password (`ORA-28001`) isn't retried: waiting won't fix it. The request gets 503 and the log says why.
- The settings, in `db.go`: `SetMaxOpenConns` and `SetMaxIdleConns` at `DB_POOL_MAX`, `SetConnMaxIdleTime` at 60 s (`idleTimeout`), each request's database work bounded at 5 s (`requestTimeout`), and the retry's backoff from 100 ms, doubling to at most 1 s, for 3 s (`retryFor`).
- The runtime user's profile never expires its password or locks it after failed sign-ins, and keeps an old password working for a day after a change, so a rotation needs no downtime (ADR 0002). Oracle delays each failed sign-in by about a second.

## Build and tests

```sh
docker build --build-context contract=contracts/whoami services/whoami                 # the image
docker build --target test --build-context contract=contracts/whoami services/whoami   # gofmt, go vet, unit tests (race detector)
docker build --target lint --build-context contract=contracts/whoami services/whoami   # exhaustruct (ADR 0008)
services/whoami/test-db.sh                                                              # the database tests
```

- **The unit tests** run the handlers behind the real token check, with tokens signed by a test key, and an in-memory store.
- **The database tests** (`db_test.go`, build tag `oracle`) run against a throwaway Oracle Free with the repository's migrations applied, signed in as `svc_whoami_app`. They cover the round trip, the 100-note limit, the runtime user's lack of DDL rights, its grants (object grants on `notes` alone, no schema privilege, the migration history neither readable nor writable, no note changed or removed), the pool against its cap, idle sessions closing, the retry after `ORA-02391`, the retry when the database is full (the PDB's `sessions` parameter set 8 above the sessions open, the rest filled by the admin user), no retry after a wrong password, no lockout after failed sign-ins, and the old password working after a change. `test-db.sh` passes extra arguments to the test binary, such as `-test.run Pool`.
- **exhaustruct** checks only the contract's types. Its command in 4.0.0 ignores `-i` and `-e` (it compiles them before parsing the flags), so the Dockerfile builds a small `main` that passes the pattern through the analyzer's `Config`.

CI's `whoami` job runs all four on every PR that touches whoami, its contract, the migrations or the local stack.

CI's `conformance` job also runs the conformance suite against whoami, black box (`tools/conformance/run.sh whoami`, #37).

## The helper package

`internal/platform` holds:

- **The token check,** ADR 0007's items 1–10 and 12. Item 11, that only the gateway can reach the service, is the network's job.
- **`DecodeJSON`,** which refuses a body of `null`, more than one JSON value, or more than 1 MiB. The generated decoders skip their required-field checks for `null` (ADR 0008, rule 2).
- **`WriteError`,** for every contract's error shape, `{"error": "…"}`.

A handler behind `Checker.Require` gets the user from `platform.UserFrom(ctx)`: the token's `namuroh_uid` and `groups`, the only claims a service may read (ADR 0005).

**Configuration,** from the environment (`platform.ConfigFromEnv`):

| Variable | Holds |
|---|---|
| `TOKEN_ISSUER` | The issuer every token's `iss` must equal: the realm's URL |
| `TOKEN_KEYS_URL` | Where the issuer publishes its keys (JWK set) |
| `TOKEN_AUDIENCE` | This service's audience |
| `TOKEN_GROUP` | This service's group |

**How the check behaves:**
- **Answers:** 401 for a missing or failing token, with `WWW-Authenticate: Bearer`, and 403 for a valid token without the group. The caller gets a short reason; the log gets the full one, never the token.
- **Tokens:** RS256 only. Expiry has 5 s of leeway, and configuration can't set more than 30 s. `namuroh_uid` must be a UUID in canonical lowercase, so each user has one spelling.
- **Keys:** refreshed every 15 minutes. A key ID the service hasn't seen triggers a refresh at most once a minute, counted apart from those. A request over that limit is refused at once rather than held, and no request waits more than 2 s for a refresh.
