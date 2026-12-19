# app

The single-page app (ADR 0018): Preact with preact-iso, in TypeScript, built by Vite. Its routes known at build time are pre-rendered, and each published page as it's published, by the renderer built from the same source (ADR 0019); Caddy's stock image, pinned by digest, serves both. The front door (`services/proxy/`) sends it every path on the site's name but the gateway's. It calls the services through the gateway at `/api/{service}/`, on the same origin, so the browser sends the session cookie itself; the app holds no token.

## Routes

| Route | What it shows | Its file |
|---|---|---|
| `/` | The home page, a placeholder until the pages service (Stage 2) | Pre-rendered |
| `/me` | The signed-in user, from whoami (`/api/whoami/me`); outside whoami's group, whoami's refusal | Pre-rendered, loading |
| `/admin`, `/admin/*` | The admin area, shown to the `admin` group, from `/api/session`; to others signed in, a refusal. `/admin/pages`, every page with its status and last update; `/admin/pages/new` and `/admin/pages/edit/{slug}`, the editor | The bare shell, for every address, not indexed |
| `/{slug}` | A page from the pages service (`/api/pages/published/{slug}`, public), its Markdown rendered by `src/markdown.tsx`; with no published page, or an address that isn't a slug, the not-found page | The page's own file, written by the renderer when it's published, with 200: its title, description, Open Graph tags, canonical link, content, and the page as data. With no published page, the not-found file with 404 |
| anything else | The not-found page | Pre-rendered, served with 404 |

**One address per page:** a trailing slash gets a 308 to the address without it, keeping the query.

The nav offers **sign-in**, a full page load to `/login?return_to=<this page>`, or **sign-out**, a POST to `/logout`, then a fresh load of `/`. The gateway's paths (`/login`, `/callback`, `/logout`, `/backchannel-logout`, `/healthz`, `/api/…`) are reserved: no route uses them, and the router leaves links to them to the browser.

**Signed out** (decided 2026-12-17): on a 401 from `/api/` for a page that needs sign-in, `/me` or `/admin`, the app goes to `/` in place, replacing the history entry, and shows a dismissible notice, "You've been signed out.", with a sign-in back to that page. A direct visit signed out, a session that expired, and one ended elsewhere (sign-out in another tab, back-channel logout) all land there. The home page's own `/api/session` 401 shows no notice; nor does the nav's sign-out. The not-found page is unchanged.

**The admin area is a hint, not a guard.** `GET /api/session` gives the user's `namuroh_uid` and groups; each service the area calls still checks the group itself (ADR 0007).

**Editing pages** (Stage 2's second and third slices, `src/pages/admin-pages.tsx`): the list (`GET /api/pages/all`), and the editor: the address (new pages only), title, description and Markdown, with a live preview drawn by `src/markdown.tsx`, the public page's own components. Save keeps the page as it is, published or a draft; Publish and Unpublish save and change that; Delete asks to confirm first. Every write is conditional (ADR 0020): the editor keeps the `ETag` its page came with and sends it as `If-Match`, and a new page goes with `If-None-Match: *`, so a change made in another tab since is refused with 412, never overwritten unseen, and the editor offers to load it again. The service's 400 (its message shown), 403, 404, 412 and 413 show in the editor; a 401 goes home with the notice, as elsewhere, and unsaved edits are lost with it. After each save or delete the editor says whether the page was rendered (the answer's `rendered`): if not, the save stands, the address shows the old version (or not found) until the renderer's rebuild within 10 minutes, and **Render it now** asks again (`POST /api/pages/all/{slug}/render`).

**Hydration.** A pre-rendered file carries preact-iso's `isodata` marker, and the app hydrates it in place; the shell has none, so the app renders into it. Anything that depends on the user, such as the nav's sign-in or the session, starts as "loading" on both sides and loads in the browser, so the first render matches the file. A published page's file carries the page as `<script type="application/json" id="page-data">` and the not-found file a `page-missing` marker (`src/page-data.ts`), so the first render takes the page from the file with no fetch; every later move fetches it.

## Files

- `src/app.tsx`: the routes. `src/pages/admin.tsx` (the admin area and its addresses), `src/pages/admin-pages.tsx` (the pages list and editor), `src/nav.tsx`, `src/session.tsx` (`/api/session`, who sees the admin area, and the move home when signed out), `src/notice.tsx` (the signed-out notice), `src/api.ts` (calls through the gateway; a body is cast to its contract's type, not checked, ADR 0008 rule 3), `src/pages/`.
- `src/markdown.tsx`: Markdown to Preact elements (ADR 0019). marked only tokenizes, so raw HTML is text; links other than `http:`, `https:`, `mailto:`, same-site and `#` are text; headings start at `h2`; a ` ```demo name``` ` fence is a demonstration's slot. The renderer uses it too.
- `src/routes.ts`, `check-reserved.ts`: the top-level paths a page can't take. The `test` stage fails unless the pages contract's reserved slugs cover the app's routes, the gateway's paths and the server's own, and its slug pattern is the app's (ADR 0019).
- `src/prerender.tsx`: `renderDocument`, a complete HTML document from the template and the same components: title, description, canonical link, Open Graph tags, and the page as data. `prerender.mjs` uses it at build time for each route in `routes`, plus `404.html` and `_shell.html`, and keeps Vite's `index.html` as `template.html` for the renderer.
- `render/server.ts`, the renderer, **`app-render`** (ADR 0019), the Dockerfile's `render` target: Node with the server-side bundle, which carries the components' dependencies, and `node_modules` (6.2 MB) for Ajv's. The only writer of the `published` volume: `POST /render/{slug}` reads the page from the pages service's public `GET /published/{slug}`, checks it against the pages contract's `Page` with Ajv (`render/check.ts`, compiled at start; ADR 0008, rule 3), and writes `pages/{slug}.html` (beside, then renamed over the old copy), or removes it on 404; `POST /rebuild` lists `GET /published`, a page of 200 at a time, writes every page it hasn't written at that version, and removes every other file. At start it copies its release's assets into the volume's `assets/` beside older releases', which go 30 days after their release was last current, and rebuilds every page, retrying until the pages service answers; then every 10 minutes. One request at a time, in order. It holds no data and no token, and checks none: it's on the internal `render` network with the pages service alone. `SITE_ORIGIN` (`https://namuroh.com`) for the canonical link and `og:url`, `PAGES_URL` (`http://pages:8080`). `GET /healthz` is 200 once the first rebuild is done; `node render/server.ts healthcheck` is Compose's check.
- `Caddyfile`, the app's server: a trailing slash 308 to the address without it; the shell for `/admin/*`; then the image's own file for the address, else the published page's file from the volume (mounted read-only at `/srv/_published`), else the not-found page with 404. An asset is the image's, else a kept older release's from the volume. `/404.html`, `/_shell.html` and `/_published/*` aren't addresses of their own. HTML `no-cache`; Vite's hashed assets a year, `immutable`. A CSP of `default-src 'self'` (Vite emits no inline script; the page's data is JSON, never run), `nosniff`. TLS, HSTS and the rate limits are the front door's.
- `Dockerfile`: `deps`; `gen`, each contract's types (json-schema-to-typescript, ADR 0008's settings) into `src/contract/`, never committed; `test`, `tsc` for the app and the renderer; `build`, after the type check: Vite, its server-side bundle, then the pre-render; `render`, the renderer's image; and the runtime, the last stage, the default. Both images come from one build: `tools/release/images.json` releases `app` and `app-render` from the same paths, so together.

Each contract it calls is a named build context, `contract-<service>`: `--build-context contract-whoami=contracts/whoami --build-context contract-pages=contracts/pages`. A new one goes in this Dockerfile's `gen` stage, `compose.yaml` (for `app` and `app-render`), `tools/release/images.json` (both images' `build_contexts` and `paths`) and CI's `app` path filter.

## Tests

```sh
docker build --target test --build-context contract-whoami=contracts/whoami --build-context contract-pages=contracts/pages services/app   # tsc, check-reserved, the renderer's unit tests
docker build --target render --build-context contract-whoami=contracts/whoami --build-context contract-pages=contracts/pages services/app # the renderer
tools/browser/test.sh   # the app in the local stack, through Caddy: test_app.py, and test_browser.py's sign-ins, the renderer down and back
```

`package-lock.json` is made in the build's Node image: `docker run --rm -v "$PWD/services/app:/app" -w /app node:26-trixie-slim@sha256:… npm install --package-lock-only --ignore-scripts`.
