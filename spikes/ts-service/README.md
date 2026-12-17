# TypeScript service (spike, throwaway)

TypeScript's first service, Stage 2's pages, needs three things the earlier spikes didn't check in TypeScript: a token library (#39), a contract server (#44), and a decision on a runtime validator (#48). This spike is whoami's contract (`contracts/whoami`) served by Node, against whoami's schema as whoami's runtime user. It's a proof, not the pages service. ADR revisions are proposed outside the repo, for review.

**Status (2026-12-17):** passes the whole conformance suite, 85 of 85 checks with no token in its log, as whoami does. With real exchanged tokens from the local stack's Keycloak, it accepts alice's and refuses carol's. Its own runs are on namurim (Linux arm64, rootless Docker).

## Choices

| What | Chosen | Rejected |
|---|---|---|
| Runtime | Node 26 (LTS), `node:26-trixie-slim` pinned by digest. Node runs the `.ts` files directly (type stripping); `tsc` 7.0.2 only checks them, in the build | Node 24: in maintenance only from 2026-10 |
| Token library (#39) | **jose 6.3.1**, no dependencies: `jwtVerify` with `createLocalJWKSet`, and a small key cache of our own (`src/token.ts`, `Keys`) | jose's own `createRemoteJWKSet` (below). `jsonwebtoken` (no JWKS, callbacks, ten dependencies) with `jwks-rsa` (more dependencies). `fast-jwt` with `get-jwks` (two packages for what jose does alone) |
| HTTP (#44) | **`node:http`**, no framework. Three routes in a table; Node's own `URLPattern` covers path parameters when they come | Hono 5 with `@hono/node-server` (2 packages, no dependencies; worth it if middleware grows). Fastify 5 (41 packages, 16 MB, its own Ajv and logger) |
| Generated types (#44) | json-schema-to-typescript 16.0.0, ADR 0008's settings unchanged | `openapi-typescript`: generates from OpenAPI, and ADR 0008 makes JSON Schema the source |
| Runtime validator (#48) | **Ajv 8.20.0** (`Ajv2020`, strict) with ajv-formats 3.0.1, against the contract's own `contract.json`, loaded at start | zod and TypeBox: the schema written a second time in TypeScript, which can drift from the contract. Hand-written checks: the same drift, per field. Ajv's standalone code generation: no runtime dependency less, since its output still imports Ajv's runtime helpers |
| Database | node-oracledb 26.1.0, thin mode (no Instant Client) | |

Runtime packages: jose, oracledb, ajv (with its 4 small dependencies) and ajv-formats, 8.1 MB in all. The runtime image is 404 MB uncompressed, 390 MB of it `node:26-trixie-slim`.

## jose's remote key set fails ADR 0007, item 9

`check/remote-jwks.ts` runs jose's `createRemoteJWKSet` with its defaults against a local key server that counts fetches, as S3 checked Go's and Python's libraries. Defaults: a 30 s cooldown, a 10-minute cache, a 5 s timeout.

| Case | Result | Item 9 says |
|---|---|---|
| A new key, published just after the last fetch | Refused at once, no fetch, until 30 s after that fetch | Refresh for an unknown key ID once a minute, **counted apart from the timer's refreshes** |
| 50 unknown key IDs within the cooldown | All refused, no fetch | Limited: as asked |
| The issuer down, the cache past its age (scaled to 2 s) | Every request refused, **valid tokens under known keys included**, and **each request fetched again** (5 requests, 5 fetches) | Keep the keys, refresh on a timer |
| The issuer slow, the cache past its age | The request waited **5,001 ms**, then was refused | Never make a request wait long |

The cooldown counts from the last fetch of any kind, and refreshes happen only on a request, never on a timer. So the spike uses jose for the signature and claims, and holds the keys itself, as S3's Python service did: fetched at start, refreshed every 15 minutes on a timer, keeping the old keys on a failure; on an unknown key ID, a refresh at most once a minute, counted apart, with a request waiting at most 2 s.

## The token check (`src/token.ts`)

ADR 0007's items, by line:
- item 2: `algorithms: ["RS256"]`; items 3 and 4: `issuer` and `audience`, which jose requires present and equal, `aud` as a string or an array; item 5: `requiredClaims: ["exp"]`, `clockTolerance` 5 s;
- items 6 and 7: `namuroh_uid` against a lowercase UUID pattern (401), and the group in `groups` (403);
- item 8: jose also checks `nbf` and `iat` when a token has them. Both are standard; nothing else is read;
- item 12: the log gets jose's error code and message, which name a claim, never the token.

## Body checks (#48)

Each request body is checked against its shape in `contract.json` with Ajv before it is typed (`src/body.ts`, `decode`). `JSON.parse` already refuses an empty body, two values and text that isn't JSON; `null` is refused by name, as Go's `DecodeJSON` does; bodies are capped at 1 MiB. Ajv is strict, so a keyword it doesn't know fails at start, and it doesn't coerce types, fill defaults or remove fields: schemas stay open (ADR 0008).

**Without the validator** (a mutation, not committed), the suite's body checks fail 7 of 12:
- a number for `text` was **saved and answered 201** with `"text": 5`, a response that breaks the contract;
- an array, a string, `text` missing, `null` or empty: 500 from the database (`ORA-01400`);
- `text` over 1000 characters: 500 (`ORA-12899`).

So the generated types alone leave the database as the only check, and it misses type errors.

## The pool (`src/db.ts`)

ADR 0010's TypeScript row, with the waits set:

| Setting | Value | Why |
|---|---|---|
| `poolMin` | 0 | Nothing opened until a request needs it |
| `poolMax` | the cap, `DB_POOL_MAX`, default 2 | Equals the runtime user's `SESSIONS_PER_USER` (profile `svc_app_2`) |
| `poolIncrement` | 1 | One session at a time |
| `poolTimeout` | 60 | Idle connections over `poolMin` closed after 60 s |
| `queueTimeout` | 5,000 ms | With the pool full, a request waits 5 s, then gets 503 (`NJS-040`) |
| `poolPingInterval` | 60 (the default) | A connection idle over 60 s is checked before use |

A refused connection is retried with backoff for 3 s, then answered 503, as whoami does (#62); sign-in errors waiting won't fix (`ORA-01017`, `ORA-28000`, `ORA-28001`) aren't retried. That retry is untested here. Whether thin mode really hands idle sessions back is #193's measurement, not this spike's.

Bind names can't be `:uid`, which Oracle reserves (`ORA-01745`); the spike's first run failed every query on it.

## Run (local only)

```sh
spikes/ts-service/run-conformance.sh         # the conformance suite, about 3 minutes from cold
spikes/ts-service/keycloak-check.sh          # real Keycloak tokens, about 5 minutes
docker build --target check --build-context contract=contracts/whoami -t ts-spike-check spikes/ts-service
docker run --rm --network none ts-spike-check node check/remote-jwks.ts   # jose's remote key set, about 40 s
```

`run-conformance.sh` is `tools/conformance/run.sh` with the spike's own Compose file (`conformance.yaml`), since `run.sh` takes services from `tools/conformance/services/`. Both scripts start their own Compose project and remove it afterward.

Generated types: `docker build --target gen-out --build-context contract=contracts/whoami -o gen spikes/ts-service` rewrites `gen/contract.ts`. The build never uses the committed copy. The lockfile was made in the same image: `npm install --package-lock-only --ignore-scripts`.

## Layout

- `Dockerfile`: stages `deps`, `gen` and `gen-out` (ADR 0008's TypeScript settings), `check` (`tsc` against the freshly generated types) and `runtime`, with `npm ci --omit=dev --ignore-scripts`.
- `src/main.ts`: the server, the routes, the shutdown. Every path is behind the token check, as in whoami.
- `src/token.ts`, `src/body.ts`, `src/db.ts`, `src/log.ts`: what a TypeScript helper package would hold (ADR 0008), except `db.ts`'s queries.
- `check/remote-jwks.ts`: the check of jose's remote key set.
- `conformance.yaml`, `run-conformance.sh`: the suite. `keycloak.yaml`, `keycloak-check.sh`, `keycloak_check.py`: real tokens.

## Results (2026-12-17, namurim, Linux arm64, rootless Docker)

**Conformance suite:** 85 passed: 70 token checks (51 refusals with 401, 6 with 403, 12 acceptances, the key rotation), 12 body checks and 3 responses, and the log held none of the 74 tokens sent. Broken on purpose:

| Broken | Result |
|---|---|
| The body validator off | 7 failures (above) |
| The group check removed | 3 failures, the wrong-group 403s. The no-groups 403s still passed: a token without `groups` fails `Array.isArray` first |

**Real Keycloak tokens** (`keycloak-check.sh`, Keycloak 26.8.2 from `services/keycloak`): all 11 checks passed.
- alice's sign-in token, exchanged for audience `whoami` as the gateway does: `aud` `"whoami"` (a string), `azp` `local-check`, `groups` `["whoami"]`, 300 s;
- with it, `GET /me` named her by `namuroh_uid`; `GET /notes` gave `[]`; `POST /notes` saved a note (201) and `GET /notes` listed it;
- `POST /notes` with `{"text": 5}`: 400 `/text must be string`; with `null`: 400 `the body is null`;
- a token exchanged for audience `account`: 401; carol, in no group: 403;
- alice's own sign-in token, whose `aud` is `["whoami", "account"]`, was accepted: only the network keeps such callers out (ADR 0007, item 11).

## For the pages service

- Carry `src/token.ts`, `src/body.ts` and the error shape into a shared TypeScript package (ADR 0008's helper package), with unit tests, as Go's `internal/platform`.
- The conformance suite needs path parameters for `/pages/{slug}` (ADR 0007, Open), and public reads: the suite checks only secured operations.
- The pool's idle behavior waits on #193.
