# pages

The site's pages (Phase 2, Stage 2), in TypeScript, its first service: the owner's CV, resume, research and experience, as Markdown in its own schema. Its API is `contracts/pages/` (ADR 0008); the gateway serves it at `/api/pages/`:

- `GET /published/{slug}`: a published page, **to anyone, with no token.** The gateway forwards it with none, signed in or not (`PUBLIC_READS=pages=/published/*`), so the answer is the same for everyone. A slug that breaks the contract's `Slug` (its pattern, 64 characters, or a reserved name such as `admin`) gets 400; a draft, or no page, 404. HEAD too. `Cache-Control: no-cache`.
- `GET /all`: every page, drafts included, for the admin group (audience `pages`, group `admin`). `Cache-Control: no-store`.

Each path is named for what it returns, not for the service: `/published` holds published pages alone, `/all` every page. Editing (the second slice) adds `GET`, `PUT` and `DELETE /all/{slug}`.

Every other path, unknown ones included, is behind the token check (ADR 0007), so a caller without a valid token gets 401 and learns nothing about which paths exist. A database that can't give a session in time gets 503; any other failure 500, and only the log sees why.

This is the first slice: one read-only page, end to end. Editing in the admin area, then pre-rendering on publish (ADR 0019), follow.

## Files

- `src/main.ts` (the server and its shutdown), `src/service.ts` (the routes), `src/db.ts` (the pool and the queries).
- `src/platform/`: the token check (jose, with a key cache of its own: ADR 0007, item 9), the contract at runtime (Ajv, ADR 0008 rule 3), the error shape, the log. It moves to `libs/typescript/` once a second TypeScript service needs it (ADR 0012).
- `contract/contract.ts`: the types generated from the contract, committed for editors and review; `tools/contracts/check.sh --write` regenerates them, and builds generate their own.
- Its table is in `migrations/svc_pages/` (with a first page, `about`, a draft: production publishes nothing until a page is real and pre-rendered). The local stack and the tests publish it with `tools/fixtures/`, which no release holds, its users in `migrations/_admin/` (034–037).

## Configuration

| Variable | Holds |
|---|---|
| `TOKEN_ISSUER`, `TOKEN_KEYS_URL`, `TOKEN_AUDIENCE`, `TOKEN_GROUP` | The token check: the realm, its keys inside the network, `pages`, `admin` |
| `DB_DSN` | A full connect descriptor: plain TCP locally, TLS in the cloud |
| `DB_USER`, `DB_PASSWORD` | The runtime user, `svc_pages_app`. `DB_PASSWORD_FILE` instead names a file, as production hands it over (ADR 0013) |
| `DB_SCHEMA` | `svc_pages` |
| `DB_POOL_MAX` | The pool's maximum, 2 by default: the runtime user's profile cap (`svc_app_2`) |

It listens on 8080. `node src/main.ts healthcheck` asks `GET /all` without a token and expects 401.

## The pool (ADR 0010)

node-oracledb 26.1 in thin mode: `poolMin` 0, `poolMax` the cap (2), `poolIncrement` 1, `poolTimeout` 60 s, `queueTimeout` 5 s (then 503). A quiet service holds no sessions (#193). A refused connection (`ORA-02391` at the cap; `NJS-500`, `NJS-521`, `NJS-511`/`ORA-12523` with the database full) is retried with backoff for 3 s, then 503; a wrong password, a locked or expired account, or no `create session` isn't. Bind names can't be `:uid` (`ORA-01745`).

## Build and tests

```sh
docker build --build-context contract=contracts/pages services/pages                 # the image
docker build --target test --build-context contract=contracts/pages services/pages   # tsc and the unit tests
services/pages/test-db.sh                                                             # the database tests
tools/conformance/run.sh pages                                                        # the conformance suite
```

- **The unit tests** (`test/`) run the routes behind the real token check, with tokens signed by a test key, and an in-memory store; and the pool's settings.
- **The database tests** (`test-db/`) run against a throwaway Oracle Free with the repository's migrations applied, as `svc_pages_app`: the seeded page, a draft never served, a long multibyte page whole, the slug's check constraint, the runtime user's reads only, and the pool: no session at start, at most 2 under load with the rest queued, none once idle, 503 past `queueTimeout`, the profile refusing a pool set over its cap (`ORA-02391`, retried, then 503), and no retry after a wrong password.

`package-lock.json` is made in the build's Node image: `docker run --rm -v "$PWD/services/pages:/app" -w /app node:26-trixie-slim@sha256:… npm install --package-lock-only --ignore-scripts`.
