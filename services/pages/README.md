# pages

The site's pages (Phase 2, Stage 2), in TypeScript, its first service: the owner's CV, resume, research and experience, as Markdown in its own schema. Its API is `contracts/pages/` (ADR 0008); the gateway serves it at `/api/pages/`:

- `GET /published/{slug}`: a published page, **to anyone, with no token.** The gateway forwards it with none, signed in or not (`PUBLIC_READS=pages=/published/*`), so the answer is the same for everyone. A slug that breaks the contract's `Slug` (its pattern, 64 characters, or a reserved name such as `admin`) gets 400; a draft, or no page, 404. HEAD too. `Cache-Control: no-cache`.
- `GET /published`: every published page's slug and `updated_at`, by slug, 200 at a time, **to anyone, with no token**: the renderer's rebuild reads it from inside the network (ADR 0019). With `next` in the answer, more follow: `GET /published?after={next}`. Drafts are never listed. The gateway doesn't make it public: signed out, `/api/pages/published` is 401.
- `GET /all`: every page, drafts included, for the admin group (audience `pages`, group `admin`). `Cache-Control: no-store`.
- `GET /all/{slug}`: one page, draft or not, with its Markdown and whether it's published, for the admin group's editor. Its `ETag` is the page's version. 404 for none.
- `PUT /all/{slug}`: creates or replaces a page (`title`, `description`, `markdown`, `published`; the service sets `updated_at`), for the admin group. **Every write is conditional** (ADR 0020): `If-None-Match: *` creates, 201, and a page with the slug already gets 412; `If-Match` with the page's ETag replaces, 200, and a page changed since (another tab) or gone gets 412; neither, 428. The answer is the page, with its new `ETag`.
- `DELETE /all/{slug}`: deletes a page, with `If-Match`, for the admin group: 200, `{"rendered": …}`; 412 for a page changed since; 404 for none, with or without the header; 428 without it.
- `POST /all/{slug}/render`: asks the renderer to bring the page's file up to date now, for the admin group: 200, `{"rendered": …}`. It changes no page and no version.

**Rendering (ADR 0019):** after a `PUT` or `DELETE` commits, never before, the service calls the renderer, `POST {RENDER_URL}/render/{slug}`, with a 5-second timeout: the renderer reads the page back from `GET /published/{slug}` and writes its file, or removes it for a draft or a deleted page. The answer says how that went, `rendered`: in the page for `PUT`, and the body for `DELETE`. **A render failure never fails the save:** the write stands, `rendered` is false, and the renderer's rebuild, at its start and every 10 minutes, repairs the file. `src/render.ts`.

A body is read up to 2 MiB (`MAX_BODY`; over it, 413), which holds any valid page as `JSON.stringify` sends it, then checked against the contract's `PageInput` with Ajv: anything else, `null` included, is 400, before any condition is looked at. So is text with a lone surrogate (an unpaired `\ud800` escape), which JSON allows but node-oracledb stores as U+FFFD, so the page saved wouldn't be the page checked (ADR 0008, rule 3). A reserved or malformed slug is 400 on every route. The version is `updated_at` in UTC to the microsecond, compared in SQL as stored; every write moves `updated_at` on by at least a microsecond, so no two versions of a page share one, even if the clock steps back.

Each path is named for what it returns, not for the service: `/published` holds published pages alone, `/all` every page, and is where they're edited.

Every other path, unknown ones included, is behind the token check (ADR 0007), so a caller without a valid token gets 401 and learns nothing about which paths exist. A database that can't give a session in time gets 503; any other failure 500, and only the log sees why.

Editing in the admin area is the second slice; pre-rendering on publish (ADR 0019) is the third.

**The renderer is on a network of its own** with this service (`render`, internal), and this service is also on the project's network, for the gateway.

## Files

- `src/main.ts` (the server and its shutdown), `src/service.ts` (the routes), `src/db.ts` (the pool and the queries), `src/render.ts` (the call to the renderer).
- `src/platform/`: the token check (jose, with a key cache of its own: ADR 0007, item 9), the contract at runtime (Ajv, ADR 0008 rule 3), the error shape, the log. It moves to `libs/typescript/` once a second TypeScript service needs it (ADR 0012).
- `contract/contract.ts`: the types generated from the contract, committed for editors and review; `tools/contracts/check.sh --write` regenerates them, and builds generate their own.
- Its table is in `migrations/svc_pages/` (with a first page, `about`, a draft: production publishes nothing until a page is real and pre-rendered). The local stack and the tests publish it with `tools/fixtures/`, which no release holds, its users in `migrations/_admin/` (034–037). The runtime user reads and writes `pages` alone, through object grants (`004` writes, `005` reads), so not the schema's migration history and no later table (#224); `006` revokes the schema privilege `003` granted.

## Configuration

| Variable | Holds |
|---|---|
| `TOKEN_ISSUER`, `TOKEN_KEYS_URL`, `TOKEN_AUDIENCE`, `TOKEN_GROUP` | The token check: the realm, its keys inside the network, `pages`, `admin` |
| `DB_DSN` | A full connect descriptor: plain TCP locally, TLS in the cloud |
| `DB_USER`, `DB_PASSWORD` | The runtime user, `svc_pages_app`. `DB_PASSWORD_FILE` instead names a file, as production hands it over (ADR 0013) |
| `DB_SCHEMA` | `svc_pages` |
| `DB_POOL_MAX` | The pool's maximum, 2 by default: the runtime user's profile cap (`svc_app_2`) |
| `RENDER_URL` | The renderer's origin, `http://app-render:8080`; required |

It listens on 8080. `node src/main.ts healthcheck`, Compose's check every 2 s, asks the liveness listener on `127.0.0.1:8081`, inside the container alone (`src/liveness.ts`): 200 while the API's server listens, and no log line. It used to ask `GET /all` without a token and expect 401, which logged every probe as a refused request, about 37,000 lines a day, pushing real logs out of Docker's rotation; refused requests to the API are still logged.

## The pool (ADR 0010)

node-oracledb 26.1 in thin mode: `poolMin` 0, `poolMax` the cap (2), `poolIncrement` 1, `poolTimeout` 60 s, `queueTimeout` 5 s (then 503). A quiet service holds no sessions (#193). A refused connection (`ORA-02391` at the cap; `NJS-500`, `NJS-521`, `NJS-511`/`ORA-12523` with the database full) is retried with backoff for 3 s, then 503; a wrong password, a locked or expired account, or no `create session` isn't. Bind names can't be `:uid` (`ORA-01745`).

## Build and tests

```sh
docker build --build-context contract=contracts/pages services/pages                 # the image
docker build --target test --build-context contract=contracts/pages services/pages   # tsc and the unit tests
services/pages/test-db.sh                                                             # the database tests
tools/conformance/run.sh pages                                                        # the conformance suite
```

- **The unit tests** (`test/`) run the routes behind the real token check, with tokens signed by a test key, an in-memory store and a stand-in renderer that reads the page back when called: the public reads and the list's paging, the admin group's routes, the conditional writes (412, 428), the body checks (400) and the size limit (413); the render call after each commit, none for a refused write, and a renderer that's down failing no save; the call to the renderer itself (200, a refusal, a timeout, no answer); and the pool's settings.
- **The database tests** (`test-db/`) run against a throwaway Oracle Free with the repository's migrations applied, as `svc_pages_app`: the seeded page, a draft never served, the published list a page of 200 at a time, a long multibyte page whole, the slug's check constraint; editing: create, replace and delete, each version newer than the last even when the clock steps back, a stale version refused, one of two writes at once let through; the runtime user's grants (object grants on `pages` alone, no schema privilege) and its reading and writing `pages` and nothing else (the migration history neither readable nor writable, not another schema, no DDL); and the pool: no session at start, at most 2 under load with the rest queued, none once idle, 503 past `queueTimeout`, the profile refusing a pool set over its cap (`ORA-02391`, retried, then 503), and no retry after a wrong password.

`package-lock.json` is made in the build's Node image: `docker run --rm -v "$PWD/services/pages:/app" -w /app node:26-trixie-slim@sha256:… npm install --package-lock-only --ignore-scripts`.
