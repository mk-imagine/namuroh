# ADR 0020: The pages service, and public reads through the gateway

**Status:** Accepted (2026-12-17). Proposed 2026-12-17. **Revised 2026-12-18** (proposed and accepted the same day): editing, the second slice (#199). The write routes and their statuses, every write conditional on the page's version, the runtime user's write grant on `pages` alone, the body limits, and the headers the gateway forwards; nothing published in production until pages are pre-rendered. Revises ADR 0006 (the forwarded headers) and ADR 0009 (the fingerprint's object grants). **Revised 2026-12-18 by ADR 0019:** `GET /published` and `POST /all/{slug}/render` added, and DELETE answers 200 with `rendered`. **Revised 2026-12-19 by ADR 0022:** quake watch's list is the second public read, `quakes=/recent`. **Revised 2026-12-22 by ADR 0025:** the lottery calculator's five public reads, and its draws from its slice 3. **Revised 2026-12-23 by ADR 0018:** a public read's answer comes back compressed, as the request's `Accept-Encoding` asks (#259). **Revised 2026-12-23** (proposed 2026-12-22, accepted 2026-12-23): the runtime user reads `pages` through an object grant (`svc_pages/005`); `006` revokes slice 1's schema privilege (#224). **Revised 2026-12-31 by ADR 0025** (accepted 2027-01-01): the lottery calculator's sixth public read, its current jackpots.
**Revises:** ADR 0006, item 4, and ADR 0018, "The gateway serves the services under `/api/{service}/`": a service's declared public reads are forwarded with no token. ADR 0019's paths for the pages service: `GET /pages/{slug}` is now `GET /published/{slug}` (`/api/pages/published/{slug}` through the gateway).

## Context

Stage 2's pages service holds the owner's CV, resume, research and experience as Markdown in its own schema (Phase 2 plan, Stage 2). Its first slice serves one read-only page end to end (#199). Three things weren't decided:

1. **Who may read a published page.** The site is public, and ADR 0019's renderer reads pages without a session. But ADR 0006 and ADR 0018 make everything under `/api/` need sign-in: 401 when signed out.
2. **The schema:** the table, and where the reserved slugs live.
3. **The runtime user's password:** a new production secret.

## Decision

**1. Reading a published page needs no sign-in. The gateway passes it, declared per service, with no token.**
- The gateway takes `PUBLIC_READS`, `service=/pattern`, comma-separated: `pages=/published/*,quakes=/recent` (quake watch's, revision 2026-12-19, ADR 0022). The lottery calculator's add `lottery=/games`, `lottery=/games/*`, `lottery=/games/*/value`, `lottery=/games/*/curve` and `lottery=/games/*/payout`, and from its slice 3 `lottery=/current`, then `lottery=/games/*/draws`: exact patterns, not `lottery=/games/*/*`, which would make public any later route under a game (revisions 2026-12-22 and 2026-12-31, ADR 0025). A pattern's segments are literals or `*`, exactly one non-empty segment. Its service must be in `SERVICES`, and have no base path.
- **Only GET and HEAD.** The gateway builds the upstream URL, parses it, and matches the parsed path, so dot segments and `%2e%2e` are resolved before matching, and what matches is exactly what is sent.
- **A match is forwarded with no token, no session lookup and no cookie, signed in or not.** So a public answer never depends on who asks, costs no token exchange, and works for a visitor who was never signed in. Only `Accept` goes along. Status, `Content-Type`, `Cache-Control` and the body come back as for any service. The gateway compresses that answer, Brotli or gzip as the request's `Accept-Encoding` asks, with `Vary: Accept-Encoding` whether compressed or not: it is the same for every caller, so its size can leak no secret (revision 2026-12-23, ADR 0018).
- **Everything else is unchanged:** signed out, 401 with the error shape, never a redirect.
- **The service decides too.** Its contract marks the operation `security: []`; it serves that route without reading any token, and every other route, unknown ones included, stays behind its own token check (ADR 0007). The conformance suite checks public operations from the contract: answered with no token, 400 for each path value that breaks its schema, 404 for one that names nothing.
- **Why the gateway, not the others:**
  - **Caddy routing `/api/pages/published/*` straight to the service:** a second way into a service, around the gateway's one place for forwarding rules, header stripping and the body limit; and the front door would need to know services' paths.
  - **The gateway forwarding every signed-out request without a token, for the service to decide:** every service's whole surface reachable by anyone, and the app's uniform 401 ("not signed in") lost, since a service's 401 means a bad token.
  - **Forwarding a signed-in user's token on public reads too:** an answer that could differ by user would no longer be safely public, and each read would cost an exchange.

**The service's paths are named for what each returns, not repeating the service's name:**

| Path | Through the gateway | Returns | Who |
|---|---|---|---|
| `GET /published/{slug}` (and HEAD) | `/api/pages/published/{slug}` | One published page; a draft or no page is 404 | Anyone, no token |
| `GET /all` | `/api/pages/all` | Every page, drafts included | The admin group |

`/api/pages/pages/{slug}`, the service's name twice, said nothing about which pages a path returns. Editing (the second slice) adds `GET`, `PUT` and `DELETE /all/{slug}` for the admin group, so `/published/*` stays read-only and public, and `/all/*` stays the admin's.

**2. The schema: `svc_pages.pages`, one row per page.**

| Column | Type | Why |
|---|---|---|
| `slug` | `varchar2(64 char)` primary key, checked against the contract's pattern | The page's address, `/{slug}` |
| `title` | `varchar2(200 char)` not null | The page's `h1`, `<title>` and `og:title` |
| `description` | `varchar2(300 char)` not null | The link preview's text |
| `markdown` | `clob` not null | Up to 200,000 characters, past any `varchar2` |
| `published` | `boolean` default false, not null | A draft is never served: `GET /published/{slug}` answers 404 |
| `created_at`, `updated_at` | `timestamp with time zone` default `systimestamp` | `updated_at` is in the page's answer |

- **Reserved slugs: the contract's alone** (ADR 0019, `contracts/pages`' `Slug.not.enum`), not a database constraint. The list grows with the app's routes; a second copy would drift. The database checks only the pattern, which doesn't change. The service checks the whole `Slug` with Ajv against the contract, and the app's build fails unless the list covers its routes and its slug pattern is the contract's (`check-reserved.ts`).
- Empty strings are `NULL` in Oracle, so the contract makes `title`, `description` and `markdown` at least one character.
- **The runtime user reads only** (`select any table on schema svc_pages`); editing adds the write grants with its own migration (revision 2026-12-18: an object grant on `pages` alone, below). It now reads through an object grant on `pages` too (`svc_pages/005`), and `006` revokes the schema privilege, which also read the schema's migration history (revision 2026-12-23, #224).
- **A first page, `about`, with placeholder text, is a migration, as a draft.** Nothing is public in production until a page is real and pre-rendered (the third slice). The local stack and the tests publish it with `tools/fixtures/`: a run-once `fixtures` service in `compose.yaml`, after the migrations, as the schema's owner. It is never in a release: no image builds from it, the release's compose file never names it (a release test checks both), and the deployer's allowlist refuses bind mounts anyway. `apply-check` runs the migrations alone and fails if they leave any page published.
- **The admin list,** `GET /all` (drafts included), is for the admin group: the pages audience, group `admin` (ADR 0005). It is the service's one secured operation in this slice, so the conformance suite's token checks run against TypeScript from the first slice.

**3. The pool and the secrets.**
- `svc_pages_app` on profile `svc_app_2`; the pool is ADR 0010's TypeScript row with `poolMax` 2. The services' caps: whoami 2, pages 2, 4 of 22.
- `svc_pages` (owner, profile `svc_owner`) and `svc_pages_app` are `SVC_` users, so the nightly backup exports them and its fingerprint covers them with no change (ADR 0009).
- **Two new Vault secrets,** `db-svc-pages-owner` and `db-svc-pages-runtime`, in `infra/vault.tf`'s `vm_secret_names`, the release's compose file and the drill. Created in the console before the release that needs them deploys; machine-only values, so Vault generates them (ADR 0013).

## Evidence

The local stack from empty, 2026-12-17 (namurim, arm64):
- The browser test: 19 and 5 pass. Signed out, `GET /api/pages/published/about` is 200 with no cookie set, `no-cache`; an unknown slug 404, a reserved or malformed one 400, the list (`/api/pages/all`), the old `/api/pages/pages/*` and any other path 401, a `PUT` 401. Dot segments sent as is, from the public route to the list (`/published/../all`, `%2e%2e`, `%2E%2E`, `about/../..`), all answer 401. The app renders the page, title as h1, sections from h2, and a move to it fetches once with no document load.
- The conformance suite: pages 40 passed, 5 skipped (no request bodies yet), none of its 23 tokens in its log; whoami 85 passed, 3 skipped, unchanged.
- The pool: no session at start, at most 2 under load with the rest queued, none once idle; 503 past `queueTimeout`; `poolMax` 3 is refused by the profile (ORA-02391), retried, then 503.
- The runtime user can't write (ORA-01031 or ORA-41900). A draft is never served.
- The migrations alone publish no page (`apply-check`); a seed changed to published fails it. A release image or compose file holding `tools/fixtures` fails the release tests.
- The nightly backup's fingerprint holds `SVC_PAGES.PAGES` and both users, and a restored copy matches it. Excluding `SVC_PAGES` from the fingerprint fails that check.
- The gateway: 29 unit tests; allowing any method, or matching before normalizing, each fails its test.

## Consequences

- **The gateway has a second forwarding path,** with no session. A wrong pattern would make an operation public; patterns are few, reviewed, and the service checks tokens on everything else anyway.
- **Public reads are cacheable** by anyone in between, since no answer depends on the caller. Pages answer `Cache-Control: no-cache`. Each varies by `Accept-Encoding` (revision 2026-12-23, ADR 0018).
- **Until the third slice, nothing is published in production,** so `/api/pages/published/{slug}` answers 404 there for every slug, and `/{slug}` shows the not-found page. The first slice is in production only as plumbing: the schema, the users, the service, the gateway's route and the backup.
- **Locally, until pre-rendering, a direct visit to a published page returns 404** with the not-found file, and the app then fetches and shows the page. The third slice fixes the status before anything is published in production.
- **The local stack and production differ in one row:** `about` is published locally. Anything that must hold in production is checked against the migrations alone (`apply-check`, the drill), never against the local stack.
- **A new service with public reads** adds its pattern to both compose files' `PUBLIC_READS`, and `security: []` in its contract.

## Revision 2026-12-18: editing, the second slice (#199)

### Context

The second slice edits pages in the admin area: a list, create, edit, delete, publish and unpublish. Five things weren't decided:

1. The write routes, and what each answers.
2. Whether a write may overwrite a change it never saw. There is one editor, but two browser tabs on one page is a real case: the second save silently drops the first.
3. The runtime user's write grant, and its scope.
4. How large a request body may be.
5. What the gateway forwards for conditional requests: today only `Content-Type` and `Accept` go to a service, and only `Content-Type` and `Cache-Control` come back.

### Decision

**1. The routes, all for the admin group** (audience `pages`, group `admin`), as `GET /all` is:

| Route | Answers |
|---|---|
| `GET /all/{slug}` | 200, the page (`PageRecord`: slug, title, description, markdown, published, updated_at), draft or not, with `ETag`; 404 for none |
| `PUT /all/{slug}` | Body `PageInput` (title, description, markdown, published). 201 created, or 200 replaced, with the page and its new `ETag`; 412 when the condition fails; 428 with none; 400, 413 |
| `DELETE /all/{slug}` | 204 (200 with `{"rendered": …}` since ADR 0019's revision of 2026-12-18); 412 when the condition fails; 428 with none; 404 for none |

- Every route answers 400 for a slug that breaks the contract's `Slug` (pattern, length, reserved), 401 and 403 from the token check, 503 for no database session. `Cache-Control: no-store`.
- **Checked in order:** the token, the slug, then the body (400 or 413), then the condition (400 if malformed, 428 if missing, 412 if it fails). So a bad body is 400 whatever the headers; a page that doesn't exist is 404 to DELETE whatever the condition (RFC 9110, 13.2.1: no condition is evaluated when the answer without it wouldn't be 2xx).
- The service sets `updated_at`; the body never carries it, nor the slug, which is the path's.
- **Recommended:** as above. PUT, not POST plus PATCH: a page has a natural key, its address, chosen by the editor, and the editor always sends the whole page.

**2. Every write is conditional (RFC 9110, section 13), with the page's version in an ETag.**
- `GET /all/{slug}` and every successful `PUT` answer with `ETag`, a strong entity tag: the page's `updated_at` in UTC to the microsecond (`"20261217224300123456"`).
- **To create, `If-None-Match: *`:** 412 if a page has the slug. So a new page never replaces one with the same address, typed in a second tab or by mistake.
- **To replace, `If-Match` with the ETag** the editor's copy came with: 412 if the page changed since, or is gone. A replacement never creates.
- **To delete, `If-Match` too:** 412 if the page changed since.
- **Neither: 428** (Precondition Required, RFC 6585). A write that doesn't say which version it was made from isn't accepted, so no client can lose an update by forgetting the header. `If-Match` takes one strong tag, as this service gives them: a list, `*` or a weak tag is 400.
- **The check is one statement:** `update … where slug = :s and <version> = :tag`, so two saves from the same version can't both succeed. Oracle re-evaluates the `where` of an update that waited on the row's lock, so the second sees the first's new version and changes nothing (tested: two at once, exactly one succeeds).
- **Versions never repeat.** Every write sets `updated_at` to `greatest(systimestamp, updated_at + 1 µs)`, so a page's version moves forward even if the database's clock steps back. The version is compared in SQL as stored, never through a JavaScript `Date`, which has milliseconds only.
- **The app:** the editor keeps the ETag and sends it; on 412 it says the page changed elsewhere, keeps the edits on screen, and offers to load the page again, dropping them.
- **Why not the alternatives:**
  - *Last write wins, no check:* the two-tab case loses an edit with no sign of it.
  - *`If-Match` optional:* protects only clients that remember to send it; the conformance suite and any future client could lose updates silently. 428 costs one header.
  - *A version number column:* the same guarantee, but a schema change, and `updated_at` already exists, already changes on every write, and with the 1 µs step can't repeat.
  - *The version in the body (an `expected_updated_at` field, 409):* HTTP already has the mechanism, and the body would carry a field that isn't part of the page.
- **Recommended:** conditional writes as above, required, with 412 and 428. 409 isn't used.

**3. The runtime user writes `pages`, and nothing else: an object grant, in the schema's folder.**
- `migrations/svc_pages/004_grant_app_write_pages.sql`, as the owner: `grant insert, update, delete on pages to svc_pages_app`.
- **Not a schema privilege** (`insert, update, delete any table on schema svc_pages`), as whoami's were and Keycloak's still are, and as 003's read was (revision 2026-12-23, #224: whoami's and pages' replaced; Keycloak's kept, ADR 0004): the schema's own migration history (`SCHEMA_MIGRATIONS`) is a table in the same schema, so a schema-wide write would let the service rewrite which migrations ran, and every table added later would be writable without a decision. Keycloak needs a schema privilege because Keycloak creates its own tables; pages' tables come from its migrations, so a new table gets its grant with it.
- **Not in `_admin`:** the admin folder runs before every schema folder, so on a fresh database (CI, the local stack, a restore's `--admin-only` step) the table doesn't exist yet. The owner's grant is carried by the schema's dump, so a restore brings it back.
- **The fingerprint covers it** (revises ADR 0009): until now the fingerprint held system and schema grants, which covered every runtime user's grants; this is the first object grant. `_admin/038` replaces the function, adding `object grants`: each grant on a `SVC_` schema's objects to a `SVC_` user (`grantee|owner.table|privilege`). The backup check confirms pages' three are in it; the restore check and the drill have the runtime user write a page in the restored copy, uncommitted.
- **Recommended:** the object grant, with the fingerprint extended. *Alternative:* the schema privilege, following 003's and whoami's pattern, with no fingerprint change, at the cost above.

**4. The body limits.**
- **The service: 2 MiB**, 413 over it, the body read to its end and dropped, unkept, so the client gets the answer rather than a reset. 2 MiB holds any valid page as `JSON.stringify` sends it: 200,000 characters of Markdown at most 6 bytes each (a control character escaped as `\u00XX`; 4 bytes for any other character), plus the title and description, is under 1.21 MB. A body under the limit is then checked against `PageInput` with Ajv: `maxLength` counts code points, so 200,000 characters of 4-byte emoji (800 KB) is valid, and 200,001 characters is 400.
- **The gateway: unchanged at 10 MiB,** over every service's own. A compile-time assertion keeps it at least the pages service's 2 MiB, so a valid page never meets the gateway's 413 first.
- **The front door:** Caddy sets no body limit.
- **Recommended:** as above.

**5. The gateway forwards conditional requests' headers** (revises ADR 0006, item 3's list of forwarded headers):
- To a service, signed in: `Content-Type`, `Accept`, **`If-Match` and `If-None-Match`**. Back: `Content-Type`, `Cache-Control` and **`ETag`**. Nothing else either way, as before: no cookies, no `Authorization` from the browser, no `Set-Cookie` back.
- Public reads are unchanged: GET and HEAD on `/published/*` only, with only `Accept` sent. A `PUT` or `DELETE` anywhere signed out is 401.
- **Recommended:** as above.

**Also decided while building:**
- **Editor addresses:** `/admin/pages`, the list; `/admin/pages/new`; `/admin/pages/edit/{slug}`. Under `edit/`, since `new` is a valid slug.
- **Signed out mid-edit:** the editor follows the app's existing handling (ADR 0018, decided 2026-12-17): home, with the notice. Unsaved edits are lost. A draft kept in the browser across sign-in would avoid that; not built, since sessions last 30 minutes past the last request.
- **Nothing is published in production until the third slice pre-renders pages** (decided 2026-12-18), though the admin area can publish: until then a direct visit to a published page gets the not-found file's 404, and the link preview the site's generic one.
- **Publishing is a field,** not a route: Publish and Unpublish are a PUT with `published` changed. Slice 3 renders on publish; it can see the change in the PUT that makes it.
- **The conformance suite learns conditional writes,** from the contract: for an operation with `If-Match`, it reads the ETag with the GET on the same path; a DELETE on its example path is preceded by a PUT there; and it checks 412 (stale) and 428 (none), with the version unchanged after. PUT's and DELETE's examples name `a-new-page`, which the suite makes.

### Evidence

The local stack and the tests from empty, 2026-12-17 and 2026-12-18:
- **The unit tests:** 25 pass. Create (201, `If-None-Match: *`), a second create 412; replace (200, new ETag), stale 412, gone 412; delete (204), stale 412, none 404; no condition 428; malformed conditions 400; bad bodies 400 under any conditions, nothing written; the longest page (200,000 4-byte characters) taken; 2 MiB plus one byte 413, exactly 2 MiB read; 403 outside the group before the store is asked.
- **The database tests on Oracle Free:** 14 pass. Create, replace, delete, drafts never served; each version after the last, even with `updated_at` set an hour ahead; one of two writes from the same version at once; 200,000 multibyte characters written and read whole; the runtime user writes `pages` but not `SCHEMA_MIGRATIONS`, not `svc_whoami.notes`, and no DDL.
- **The conformance suite:** pages 183 passed, none skipped (was 40 and 5): the token checks on every operation, the new ones included; 400 for each broken slug; 404; the body checks, the five that were skipped now running; 412 and 428, with the version unchanged after. whoami 85 passed, 6 skipped (the three new checks have no whoami operation). None of either's tokens in its log.
- **The gateway:** 31 unit tests, the forwarded and returned headers by allowlist among them; `PUT` and `DELETE` signed out 401, under any condition (the browser test).
- **The browser test:** 19 and 5 pass. An admin creates a page in the admin area, with the live preview; a reserved slug's 400 shown; publishes it, read signed out through the gateway and rendered by the app; a second tab's save makes the first tab's 412, shown, nothing lost; 428, 412, 413 and 400 through the gateway; unpublishes it (404); deletes it after confirming. A user outside the admin group gets 403 on every write.
- **The migrations:** `apply-check` from empty (48 checks), one DDL per file, nothing published by them; the fingerprint holds pages' three object grants and matches after a restore; the restored runtime user writes a page. `tools/migrate/test.sh`: 55 pass.
- **Each break caught:** PUT routed before the token check (2 unit tests fail); Ajv skipped (1); no size limit (1); the service skipping the condition (1); the update's version check dropped (2 database tests); DELETE made public in the gateway (1); the gateway dropping If-Match (1); the write grant missing (7 database tests); the grant made schema-wide (1, the migration history check).

### Consequences

- **A client must read before it writes,** and send what it read. The app does; anything else that edits pages (a script) must too.
- **Two tabs can't both save** from the same version: the second is told, and loads the page again. Its edits stay on screen until it does, so they can be copied over.
- **The first object grant in the database,** and the fingerprint's new `object grants` entry. A backup taken before the deploy has no such entry, so a drill comparing such a backup with a copy fingerprinted by the new function shows it as differing. The nightly runs daily and the drill monthly, so only a drill within a day of the deploy would see it.
- **whoami and Keycloak** still have schema-wide writes, their migration history included (#224). *Done (revision 2026-12-23, #224):* whoami's runtime user has object grants on `notes` alone (`svc_whoami/004`–`008`); Keycloak's keeps its schema privileges, an exception recorded in ADR 0004 with its reason.

## Open

- #217, the gateway's percent-decoded path. *Done (revision 2026-12-18 of ADR 0006):* the gateway forwards the raw path and query, so an encoded `%3F`, `%23` or `%2F` reaches a service as sent. Public reads still match on the parsed, normalized URL that is sent; the pages service decodes the slug itself and refuses one with a `/` in it (400).
- **Rendering on publish** (the third slice). *Done (ADR 0019, revision 2026-12-18):* `GET /published` lists published pages for the renderer, a save calls `POST /render/{slug}` after its commit and answers `rendered`, and `POST /all/{slug}/render` renders again on request.
