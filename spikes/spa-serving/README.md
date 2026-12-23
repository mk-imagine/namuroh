# Spike: the single-page app, and how it is served (#194)

> **Archived.** This spike's code is under the tag `archive/spike-spa-serving` (`git checkout archive/spike-spa-serving`), and isn't reused in v2. The Run steps below need that checkout.

**Status:** Run 2026-12-17 on namurim (arm64, rootless Docker), the local stack from empty. Every question passes: 7 of 7 browser checks, and the sign-in limit holds. Not carried into Stage 1 as code; the ADR decides from it.
**Issue:** #194, for the app's ADR (Phase 2, Stage 0). #195 (pre-rendering) builds on it.

## The question

The plan makes the public site a single-page app, served as a service of its own, beside the API on the same origin (Phase 2 plan, decisions table and "How a visit is served"). A direct visit gets a pre-rendered file, then the app takes over; every service's data comes through the gateway. Before choosing, this spike checks:

1. **A small framework can hydrate a pre-rendered file in place,** from the same components, with no hydration errors, and no inline script under a strict CSP.
2. **Path routing at the front door** splits one name between the gateway (`/login`, `/callback`, `/logout`, `/api/…`) and the app's own server (everything else), and keeps the sign-in rate limit.
3. **The session reaches the app's calls** with nothing in the app: same origin, the gateway's `__Host-` cookie, no token in the browser.
4. **Unknown addresses answer 404,** while the app's own routes, and every address under `/admin/`, answer 200.
5. **Contract types reach the app** from `contracts/whoami` (ADR 0008), erased at build time.
6. **Moves inside the app** fetch data only, never a document.

## Pass

All of `test_spa.py` passes against the local stack from empty, and `/login` still answers 429 past 20 a minute.

## What it is

- `app/`, the app: Preact 11 with preact-iso 2.12 (router, `hydrate`, `prerender`), TypeScript 7, built by Vite 8.
  - `src/app.tsx`: the routes `/`, `/hello`, `/me`, `/admin/*`, and a default not-found route. The gateway's paths are kept out of the router (`scope`), so `/login` is a full page load.
  - `src/pages/hello.tsx` stands in for a page the pages service would publish; `src/pages/me.tsx` calls whoami through the gateway at `/api/whoami/me`, typed by `src/contract/whoami.ts`.
  - `src/prerender.tsx` and `prerender.mjs`: at build time, the same components render `/`, `/hello`, `/me` and the not-found page into complete HTML files, each with its own title. A file carries preact-iso's `isodata` marker, so the browser hydrates it; the bare shell, `_shell.html`, has none, so the app renders into it.
  - `Dockerfile`: `gen` makes the TypeScript types from the contract (json-schema-to-typescript 16.0.0, ADR 0008's settings); `build` type-checks, bundles and pre-renders; the runtime is Caddy's stock image (`caddy:2.11.9-alpine`, the proxy's own base) serving `dist/` as static files.
  - `Caddyfile`, the app's server: a pre-rendered file for the address, or the shell for `/admin/*`, or the not-found page with status 404. HTML is `no-cache`; Vite's hashed assets are cached a year. A CSP of `default-src 'self'`.
- `Caddyfile`, the front door: `services/proxy/Caddyfile` with the site's name split by path. The gateway still serves each service at `/{service}/` (ADR 0006), so Caddy strips `/api` here. `rate_limit` is ordered before `handle`, since the split runs through `handle` blocks.
- `compose.yaml`, added to the root `compose.yaml`: the `app` service, and the spike's Caddyfile mounted over the proxy's.
- `test_spa.py`, run in `tools/browser`'s image (Playwright 1.66, Chromium) inside the stack's network.
- `run.sh`: the stack from empty as its own Compose project, the test, then the rate limit, then everything removed.

## Run

```sh
spikes/spa-serving/run.sh   # needs only Docker; KEEP=1 leaves the stack up
```

## Results

`run.sh`, 2026-12-17:

```
../spike/test_spa.py .......                                             [100%]
7 passed in 18.56s
rate limit: 20 of 25 sign-in requests let through, 5 refused with 429
```

| Question | Check | Result |
|---|---|---|
| 1. Hydration in place | `/hello` with scripts off | 200; its own title, description and text in the HTML |
| | `/hello` with scripts on | The button, inert in the HTML, counts; no `#hello` node removed from first byte to after the click; no console error, CSP included |
| 2. Routing at the front door | `/login`, `/callback`, `/api/…` to the gateway; the rest to the app | Sign-in, the callback and whoami all reached the gateway; every page and asset came from the app |
| | The sign-in limit | 20 of 25 `/login` requests let through, 5 refused with 429 |
| 3. The session | alice signs in from `/me`'s link, then `/me` calls `/api/whoami/me` | Back at `/me`; her `namuroh_uid` and `groups: whoami`. The cookie is `__Host-`, `HttpOnly`, `Secure`, `SameSite=Lax`; no token in the browser |
| | carol, in no group | whoami answers 403, and the app says so |
| | Signed out | The gateway's redirect is held back (`opaqueredirect`), and the app shows a sign-in link; no console error |
| 4. 404s and the shell | `/no-such-page` | 404, `text/html`, the app's not-found page, titled, then hydrated |
| | `/404.html`, `/_shell.html` | 404: not addresses of their own |
| | `/admin/users/42` | 200, the bare shell; the app renders "Admin: /admin/users/42" |
| 5. Contract types | `Me` from `contracts/whoami` | Generated in the `gen` stage, type-checked by `tsc`, erased from the bundle |
| 6. Moves inside the app | `/hello`, then its link to `/me` | No document requested; one `fetch` of `/api/whoami/me` |
| Headers | HTML, assets | HTML `no-cache`; assets `public, max-age=31536000, immutable`; CSP `default-src 'self'` and HSTS on the page |

**Mutation checks.** Each change below was made on purpose:
- The app clears its root, then renders (replacing the pre-rendered HTML rather than hydrating it): the hydration check fails, `__helloRemoved` 1.
- Preact's `render` in place of `hydrate`: the checks still pass. Preact's `render` reuses the DOM it finds, so nothing is replaced; the check tells hydration from replacement, not `hydrate` from `render`.

**Sizes.** The app's whole script, router and four routes included: 21.0 kB, 8.6 kB gzipped. The image is Caddy's stock image plus under 50 kB of built files. A full build (`npm ci`, `tsc`, Vite twice, the pre-render) takes about 10 s.

**Found on the way:**
- **preact-iso routes every same-origin link** in the browser, `/login` included, which would render the not-found route. Its `scope` keeps the gateway's paths out.
- **Splitting the site's name with `handle` blocks moves the limits behind them.** `services/proxy` orders `rate_limit` before `reverse_proxy`; `handle` comes earlier in Caddy's order, so the limits would never run. Ordered before `handle`, they do. `caddy adapt` shows the order.
- **A signed-out `fetch` that follows the gateway's redirect** ends at Keycloak's origin and fails without a status. Held back, it's an opaque redirect: a stopgap, until the gateway answers 401 under `/api/`.
- **`/hello/` also answers 200 with the same page.** A canonical link or a redirect is for #195.

## Framework comparison

Measured 2026-12-17 in `node:24-trixie-slim`, each a minimal app with a router, three routes, a stateful button and hydration, built by Vite for production. Not committed; the Preact figure is this spike's own app.

| | Preact 11 + preact-iso | React 19 + React Router 8 | SolidJS 1.9 + Solid Router 0.15 |
|---|---|---|---|
| Script, gzipped | 8.6 kB | 81.6 kB | 13.7 kB |
| Taking over pre-rendered HTML | `hydrate`, from preact-render-to-string; any matching HTML hydrates | `hydrateRoot`; markup must match exactly | `hydrate` needs Solid's own server render, with hydration keys, built in its SSR mode |
| JSX and TypeScript | React's model; `@preact/preset-vite` | The reference | Its own reactivity: components run once, props aren't destructured |
| Maturity | Since 2015; React's API, with `preact/compat` for React libraries | The largest ecosystem | Solid 2.0 is latest, but on 2026-12-17 `vite-plugin-solid` still wanted Solid 1, and Solid Router 2.0 wanted Solid 2: the toolchain is mid-migration |
| Contract types | `import type`, erased | Same | Same |

Generated types work the same in all three: json-schema-to-typescript's output is types only.


## What it doesn't cover

- **The gateway's `/api/` prefix and a 401 for signed-out calls.** The gateway is unchanged: Caddy strips `/api`, and a signed-out call gets the gateway's redirect to sign-in, which the app holds back (`redirect: "manual"`) and reads as signed out. That is a stopgap; the ADR moves the prefix into the gateway, which answers 401 under it.
- **Who is in the admin group,** for showing the admin area. Not built; the ADR proposes the gateway answering it.
- **Pre-rendering at publish time,** from the database, onto a volume: #195. Here every file is rendered when the image is built.
- **Page data inside a pre-rendered file,** which hydration needs when content comes from a service, not the bundle: #195.
