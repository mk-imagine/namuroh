# ADR 0020: The pages service, and public reads through the gateway

**Status:** Accepted (2026-12-17). Proposed 2026-12-17.
**Revises:** ADR 0006, item 4, and ADR 0018, "The gateway serves the services under `/api/{service}/`": a service's declared public reads are forwarded with no token. ADR 0019's paths for the pages service: `GET /pages/{slug}` is now `GET /published/{slug}` (`/api/pages/published/{slug}` through the gateway).

## Context

Stage 2's pages service holds the owner's CV, resume, research and experience as Markdown in its own schema (Phase 2 plan, Stage 2). Its first slice serves one read-only page end to end (#199). Three things weren't decided:

1. **Who may read a published page.** The site is public, and ADR 0019's renderer reads pages without a session. But ADR 0006 and ADR 0018 make everything under `/api/` need sign-in: 401 when signed out.
2. **The schema:** the table, and where the reserved slugs live.
3. **The runtime user's password:** a new production secret.

## Decision

**1. Reading a published page needs no sign-in. The gateway passes it, declared per service, with no token.**
- The gateway takes `PUBLIC_READS`, `service=/pattern`, comma-separated: `pages=/published/*`. A pattern's segments are literals or `*`, exactly one non-empty segment. Its service must be in `SERVICES`, and have no base path.
- **Only GET and HEAD.** The gateway builds the upstream URL, parses it, and matches the parsed path, so dot segments and `%2e%2e` are resolved before matching, and what matches is exactly what is sent.
- **A match is forwarded with no token, no session lookup and no cookie, signed in or not.** So a public answer never depends on who asks, costs no token exchange, and works for a visitor who was never signed in. Only `Accept` goes along. Status, `Content-Type`, `Cache-Control` and the body come back as for any service.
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
- **The runtime user reads only** (`select any table on schema svc_pages`); editing adds the write grants with its own migration.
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
- **Public reads are cacheable** by anyone in between, since no answer depends on the caller. Pages answer `Cache-Control: no-cache`.
- **Until the third slice, nothing is published in production,** so `/api/pages/published/{slug}` answers 404 there for every slug, and `/{slug}` shows the not-found page. The first slice is in production only as plumbing: the schema, the users, the service, the gateway's route and the backup.
- **Locally, until pre-rendering, a direct visit to a published page returns 404** with the not-found file, and the app then fetches and shows the page. The third slice fixes the status before anything is published in production.
- **The local stack and production differ in one row:** `about` is published locally. Anything that must hold in production is checked against the migrations alone (`apply-check`, the drill), never against the local stack.
- **A new service with public reads** adds its pattern to both compose files' `PUBLIC_READS`, and `security: []` in its contract.

## Open

- #217, the gateway's percent-decoded path: the gateway puts axum's percent-decoded `{*rest}` into the upstream URL: an encoded `%3F`, `%23` or `%2F` in a path reaches a service as `?`, `#` or `/`. Public reads match on what is actually sent, so they are safe; the fix (forwarding the raw path) changes every service's forwarding and is its own change.
