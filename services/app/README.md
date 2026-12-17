# app

The single-page app (ADR 0018): Preact with preact-iso, in TypeScript, built by Vite. Its routes known at build time are pre-rendered; Caddy's stock image, pinned by digest, serves the files. The front door (`services/proxy/`) sends it every path on the site's name but the gateway's. It calls the services through the gateway at `/api/{service}/`, on the same origin, so the browser sends the session cookie itself; the app holds no token.

## Routes

| Route | What it shows | Its file |
|---|---|---|
| `/` | The home page, a placeholder until the pages service (Stage 2) | Pre-rendered |
| `/me` | The signed-in user, from whoami (`/api/whoami/me`); outside whoami's group, whoami's refusal | Pre-rendered, loading |
| `/admin`, `/admin/*` | The admin area, shown to the `admin` group, from `/api/session`; to others signed in, a refusal. `/admin/pages`, every page with its status and last update; `/admin/pages/new` and `/admin/pages/edit/{slug}`, the editor | The bare shell, for every address, not indexed |
| `/{slug}` | A page from the pages service (`/api/pages/published/{slug}`, public), its Markdown rendered by `src/markdown.tsx`; with no published page, or an address that isn't a slug, the not-found page | None yet: the not-found file, with 404, then the app fetches the page. Pre-rendered on publish from Stage 2's third slice (ADR 0019) |
| anything else | The not-found page | Pre-rendered, served with 404 |

The nav offers **sign-in**, a full page load to `/login?return_to=<this page>`, or **sign-out**, a POST to `/logout`, then a fresh load of `/`. The gateway's paths (`/login`, `/callback`, `/logout`, `/backchannel-logout`, `/healthz`, `/api/…`) are reserved: no route uses them, and the router leaves links to them to the browser.

**Signed out** (decided 2026-12-17): on a 401 from `/api/` for a page that needs sign-in, `/me` or `/admin`, the app goes to `/` in place, replacing the history entry, and shows a dismissible notice, "You've been signed out.", with a sign-in back to that page. A direct visit signed out, a session that expired, and one ended elsewhere (sign-out in another tab, back-channel logout) all land there. The home page's own `/api/session` 401 shows no notice; nor does the nav's sign-out. The not-found page is unchanged.

**The admin area is a hint, not a guard.** `GET /api/session` gives the user's `namuroh_uid` and groups; each service the area calls still checks the group itself (ADR 0007).

**Editing pages** (Stage 2's second slice, `src/pages/admin-pages.tsx`): the list (`GET /api/pages/all`), and the editor: the address (new pages only), title, description and Markdown, with a live preview drawn by `src/markdown.tsx`, the public page's own components. Save keeps the page as it is, published or a draft; Publish and Unpublish save and change that; Delete asks to confirm first. Every write is conditional (ADR 0020): the editor keeps the `ETag` its page came with and sends it as `If-Match`, and a new page goes with `If-None-Match: *`, so a change made in another tab since is refused with 412, never overwritten unseen, and the editor offers to load it again. The service's 400 (its message shown), 403, 404, 412 and 413 show in the editor; a 401 goes home with the notice, as elsewhere, and unsaved edits are lost with it.

**Hydration.** A pre-rendered file carries preact-iso's `isodata` marker, and the app hydrates it in place; the shell has none, so the app renders into it. Anything that depends on the user, such as the nav's sign-in or the session, starts as "loading" on both sides and loads in the browser, so the first render matches the file.

## Files

- `src/app.tsx`: the routes. `src/pages/admin.tsx` (the admin area and its addresses), `src/pages/admin-pages.tsx` (the pages list and editor), `src/nav.tsx`, `src/session.tsx` (`/api/session`, who sees the admin area, and the move home when signed out), `src/notice.tsx` (the signed-out notice), `src/api.ts` (calls through the gateway; a body is cast to its contract's type, not checked, ADR 0008 rule 3), `src/pages/`.
- `src/markdown.tsx`: Markdown to Preact elements (ADR 0019). marked only tokenizes, so raw HTML is text; links other than `http:`, `https:`, `mailto:`, same-site and `#` are text; headings start at `h2`; a ` ```demo name``` ` fence is a demonstration's slot. The pre-renderer will share it.
- `src/routes.ts`, `check-reserved.ts`: the top-level paths a page can't take. The `test` stage fails unless the pages contract's reserved slugs cover the app's routes, the gateway's paths and the server's own, and its slug pattern is the app's (ADR 0019).
- `src/prerender.tsx`, `prerender.mjs`: at build time, the same components render each route in `routes` to a complete HTML file, with its own title and description, plus `404.html` and `_shell.html`. Pages' publish-time files are #195's.
- `Caddyfile`, the app's server: a pre-rendered file for the address, the shell for `/admin/*`, or the not-found page with 404; `/404.html` and `/_shell.html` aren't addresses of their own. HTML `no-cache`; Vite's hashed assets a year, `immutable`. A CSP of `default-src 'self'` (Vite emits no inline script), `nosniff`. TLS, HSTS and the rate limits are the front door's.
- `Dockerfile`: `deps`; `gen`, each contract's types (json-schema-to-typescript, ADR 0008's settings) into `src/contract/`, never committed; `test`, `tsc`; `build`, after the type check: Vite, its server-side bundle, then the pre-render; and the runtime.

Each contract it calls is a named build context, `contract-<service>`: `--build-context contract-whoami=contracts/whoami --build-context contract-pages=contracts/pages`. A new one goes in this Dockerfile's `gen` stage, `compose.yaml`, `tools/release/images.json` (its `build_contexts` and `paths`) and CI's `app` path filter.

## Tests

```sh
docker build --target test --build-context contract-whoami=contracts/whoami --build-context contract-pages=contracts/pages services/app   # tsc, check-reserved
tools/browser/test.sh   # the app in the local stack, through Caddy: test_app.py, and test_browser.py's sign-ins
```

`package-lock.json` is made in the build's Node image: `docker run --rm -v "$PWD/services/app:/app" -w /app node:26-trixie-slim@sha256:… npm install --package-lock-only --ignore-scripts`.
