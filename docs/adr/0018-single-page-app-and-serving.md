# ADR 0018: The single-page app, and how it is served

**Status:** Accepted (2026-12-17). Proposed 2026-12-17. **Revised 2026-12-17 by ADR 0019:** pre-rendering at publish time decided (#195). **Revised 2026-12-17** (proposed and accepted the same day): built (#198); `/api/session`'s shape, the group `admin`, the build's stages and contract contexts, sign-out by POST, and home with a notice when signed out. **Revised 2026-12-17 by ADR 0020:** a service's declared public reads pass the gateway with no sign-in. **Revised 2026-12-19 by ADR 0023:** no inline style either: the site's styles are Vite's hashed stylesheet.
**Spike:** spa-serving. Results in `spikes/spa-serving/README.md`.

## Context

The Phase 2 plan makes the public site a single-page app, served as a service of its own; the admin pages are part of it, and every service still checks the caller's group (decisions table). A direct visit gets a pre-rendered page or shell, then the app takes over; once running, the app fetches each service's data through the gateway ("How a visit is served"). v1's front ends (Next.js, and Vite with React and Tailwind) never called session refresh, set cookies across origins, and rendered on the client only. Phase 0 prefers light tools and runtimes. #194 asks for the framework, how the app is served beside the API from one origin, how it calls contracts with generated types (ADR 0008), how the admin area is shown, and its browser tests.

## Decision

**The framework: Preact, with preact-iso, in TypeScript, built by Vite** (decided 2026-12-17).
- preact-iso gives the router, `hydrate` and `prerender`. A file carrying its `isodata` marker is hydrated in place; the bare shell is rendered into.
- The same components render on the server: `vite build --ssr` makes the bundle the pre-renderer runs (#195).
- **Why not the others:**
  - **React with React Router:** the same model, at 81.6 kB gzipped against Preact's 8.6 kB for the same small app.
  - **SolidJS:** 13.7 kB, but hydration needs Solid's own server render with hydration keys, and on 2026-12-17 its toolchain was mid-migration to 2.0 (the Vite plugin wanted Solid 1, the router Solid 2).

**The app's server is its own container:** Caddy's stock image, pinned by digest, serving the built files.
- A pre-rendered file for the address answers 200: pages, and each route known at build time as a pre-rendered shell.
- Every address under `/admin/` gets the bare shell, 200; the app renders it. The admin area isn't indexed and has no file per address.
- Anything else gets the pre-rendered not-found page, with status 404. The shell and that page aren't addresses of their own.
- HTML is `Cache-Control: no-cache`; Vite's hashed assets are cached a year, immutable.
- A CSP of `default-src 'self'`; Vite emits no inline script. No inline style either (ADR 0023): the site's styles are one hashed stylesheet that Vite builds and links, and no HTML carries a `<style>` element or a `style` attribute. Script may still set styles through the CSSOM, which the CSP allows.

**Routing is Caddy's, by path, on the site's one name** (ADR 0017's proxy):
- To the gateway: `/login`, `/callback`, `/logout`, `/backchannel-logout`, `/healthz` and `/api/*`.
- Everything else to the app's server.
- `rate_limit` is ordered before `handle`, so the limits still run ahead of the split.
- These paths are reserved: no app route or page uses them.

**The gateway serves the services under `/api/{service}/`** (revises ADR 0006, item 4).
- Signed out, a call under `/api/` gets 401 with the error shape, never a redirect, except a service's declared public reads (revision 2026-12-17, ADR 0020), such as a published page at `/api/pages/published/{slug}`. A redirect followed by `fetch` ends at Keycloak's origin and fails without a status.
- The app sends the user to `/login?return_to=<its path>` as a full page load.
- Sign-out is a POST from a form, not a link (ADR 0006, item 6); the app sends it with `fetch`, then loads `/` (revision 2026-12-17).
- On a 401 from the API, or a signed-out visit to a page that needs sign-in, the app goes to the home page with a signed-out notice and a sign-in link back to that page (decided 2026-12-17).

**The session reaches the app's calls by being same-origin.** The browser sends the gateway's `__Host-` cookie itself, and `Origin` on writes. The app holds no token and never refreshes; the gateway does (ADR 0006, item 5).

**Contract types:** the app's Dockerfile has a `gen` stage that generates each contract it calls with json-schema-to-typescript (ADR 0008's settings), to `src/contract/<service>.ts`, imported with `import type` only. Responses are cast, not checked (ADR 0008, rule 3), until #48 decides on a validator.
- Each contract is the named build context `contract-<service>` (revision 2026-12-17). The generated types aren't committed, so the contracts check (`tools/contracts/check.sh`) skips the app.
- The `build` stage follows the `test` stage's type check, so no image is built from code that fails it (revision 2026-12-17).

**The admin area is a hint, not a guard.**
- The gateway answers `GET /api/session` with the signed-in user's `namuroh_uid` and groups, from its own access token.
- **Its shape** (decided 2026-12-17): `{"namuroh_uid": "<uuid>", "groups": ["…"]}`, `Cache-Control: no-store`; 401 signed out. The token is refreshed first if need be, and read without checking it again: the gateway took it from the issuer itself.
- **The admin group is `admin`** (decided 2026-12-17), in production's realm with no members; people are added to it by hand (ADR 0005).
- The app shows the admin area to the admin group; each service called from it still checks the group itself (ADR 0007).

**Browser tests:** `tools/browser` (Playwright for Python, Chromium) gains the app's checks, against the local stack with the app's container added, in CI as now (ADR 0011). The app's image has a `test` stage that type-checks.

**Layout** (ADR 0012): `services/app/`, built with each contract it calls as a named build context; Dependabot follows its `package.json` and Dockerfile (ADR 0016).

## Evidence

The spa-serving spike, the local stack from empty, 2026-12-17 (namurim, arm64): 7 of 7 browser checks.

| Check | Result |
|---|---|
| `/hello` with scripts off | 200, its own title, description and text in the HTML |
| `/hello` with scripts on | Hydrated in place: no pre-rendered node removed, the button works, no console or CSP error |
| Signed out, `/me` | A sign-in link; through Keycloak, alice returns to `/me` |
| `/me` calling `/api/whoami/me` | alice's `namuroh_uid` and groups; cookie `__Host-`, `HttpOnly`, `Secure`, `SameSite=Lax`; no token in the browser |
| carol, in no group | whoami answers 403; the app shows it |
| `/hello`, then its link to `/me` | No document requested; one `fetch` |
| `/no-such-page` | 404, the app's not-found page, hydrated |
| `/admin/users/42` | 200, the shell, rendered by the app |
| `/login`, 25 times from one address | 20 let through, 5 refused with 429 |

A mutation, the app clearing its root before rendering, fails the hydration check. Sizes: the app's script is 21.0 kB, 8.6 kB gzipped; the image is Caddy's stock image plus under 50 kB.

The spike left the gateway unchanged: Caddy stripped `/api`, and the app held back the gateway's redirect and read it as signed out. That was a stopgap; the gateway's prefix and 401 above replace it.

## Consequences

- **The gateway changes:** the `/api/` prefix, 401 there, and `/api/session`. Its browser test moves from `/whoami/…` to `/api/whoami/…`.
- **Caddy's site block splits by path,** with `rate_limit` before `handle`.
- **A new container,** of the stock Caddy image the proxy already builds on.
- **Pre-rendered files name hashed assets,** so a new app release and the files must agree: #195 decides how.
- **The gateway's paths are reserved** at the root, for the app and for page slugs.
- **TypeScript checks types at build time only;** responses are cast until #48.

## Open

- **Pre-rendering at publish time:** *Decided in ADR 0019* (#195).
- **`/api/session`'s shape,** decided with the admin area in Stage 1. *Decided (revision 2026-12-17):* under "The admin area is a hint, not a guard".
- **The contracts check** (`tools/contracts/check.sh`) assumes one contract per service folder; the app consumes several. *Decided (revision 2026-12-17):* the app's generated types aren't committed, so the check skips it.
- **Whether `/backchannel-logout` stays reachable through Caddy:** only Keycloak, inside the network, calls it.
