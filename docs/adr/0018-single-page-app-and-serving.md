# ADR 0018: The single-page app, and how it is served

**Status:** Accepted (2026-12-17). Proposed 2026-12-17. **Revised 2026-12-17 by ADR 0019:** pre-rendering at publish time decided (#195). **Revised 2026-12-17** (proposed and accepted the same day): built (#198); `/api/session`'s shape, the group `admin`, the build's stages and contract contexts, sign-out by POST, and home with a notice when signed out. **Revised 2026-12-17 by ADR 0020:** a service's declared public reads pass the gateway with no sign-in. **Revised 2026-12-19 by ADR 0023:** no inline style either: the site's styles are Vite's hashed stylesheet. **Revised 2026-12-23** (proposed 2026-12-22, accepted 2026-12-23): what is compressed, where, and what never is (#259). The app's files are compressed at build time, published pages per request, and public reads at the gateway; the front door compresses nothing, passes each browser's `Accept-Encoding` on, and adds the `Vary` Keycloak leaves off its gzipped theme files; nothing that depends on the session or the sign-in is compressed. This also revises ADR 0017's front door and ADR 0020's public reads (their answers come back compressed). **Revised 2026-12-29 by ADR 0023:** `/favicon.ico` is a file at the root (#292).
**Spike:** spa-serving. Results in `spikes/spa-serving/README.md`.

## Context

The Phase 2 plan makes the public site a single-page app, served as a service of its own; the admin pages are part of it, and every service still checks the caller's group (decisions table). A direct visit gets a pre-rendered page or shell, then the app takes over; once running, the app fetches each service's data through the gateway ("How a visit is served"). v1's front ends (Next.js, and Vite with React and Tailwind) never called session refresh, set cookies across origins, and rendered on the client only. Phase 0 prefers light tools and runtimes. #194 asks for the framework, how the app is served beside the API from one origin, how it calls contracts with generated types (ADR 0008), how the admin area is shown, and its browser tests.

Until the revision of 2026-12-23, nothing the site served was compressed (#259): neither Caddyfile had an `encode` directive, so the app's script (111.8 kB), its stylesheet, the pre-rendered pages and the API's JSON all travelled at full size. Only Keycloak's theme files were compressed, by Keycloak itself: gzip for a browser that asks, but with no `Vary: Accept-Encoding`.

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
- `/favicon.ico` is a file, for clients that look there without a link (revision 2026-12-29, ADR 0023).
- Anything else gets the pre-rendered not-found page, with status 404. The shell and that page aren't addresses of their own.
- HTML and `/favicon.ico` are `Cache-Control: no-cache`; Vite's hashed assets are cached a year, immutable.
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

**Compression: only what is the same for every visitor** (decided 2026-12-23, #259). A compressed answer's size shows how much of it repeats. So an answer that holds a secret beside text an attacker can choose can leak the secret, one guess at a time, to anyone who sees the sizes (BREACH). The rule is by kind of answer, not by route: what is the same for every visitor is compressed, and nothing that depends on the session or the sign-in is.
- **The app's files, at build time.** `compress.mjs`, the build stage's last step, writes a Brotli copy (quality 11) and a gzip copy (level 9) beside each text file in `dist/`: the hashed script, stylesheet and map, each pre-rendered route, the shell and the not-found page. It uses Node's own zlib, so no package is added. The app's server sends the copy a browser accepts (`file_server { precompressed br gzip }`), Brotli first. These files never change once built, so the best ratio costs no request anything. The renderer already copies every file in the release's `assets/` into the volume, so the assets' copies go with them.
  - **No zstd copy.** At its highest level, zstd's copy was larger than Brotli's for every file measured, and every browser that sends zstd also sends Brotli.
- **Published pages, per request.** The renderer writes them at run time, so the app's server gzips them as it sends them (`encode gzip`). That also covers any file that has no copy, such as an older release's asset. No copy is written beside a page, because a copy rewritten apart from its page could go stale, and a page is a few kB.
  - **gzip, not zstd.** At Caddy's default levels, gzip came out smaller than zstd on every page measured (`/about`: 884 bytes against 943), and at a few kB the speed zstd buys doesn't matter.
- **The compressed copies are no address of their own.** A request for `*.br` or `*.gz` gets 404, as `/404.html` and `/_shell.html` do.
- **Public reads, at the gateway** (revises ADR 0020). A public read is forwarded with no session and no token, so its answer is the same for every caller. The gateway compresses those answers alone, as the request's `Accept-Encoding` asks: Brotli at quality 4 (tower-http's default, as nginx's) or gzip, streamed.
  - **Not at the front door.** Only the gateway knows which requests are public reads, by the path as it normalizes them (ADR 0020, #217). Caddy's path matcher decodes and cleans paths its own way: it matches `/api/quakes/%72ecent` to `/api/quakes/recent`, which the gateway forwards with the session, and its `*` spans segments where the gateway's matches one. A list of public reads in the Caddyfile would be a second copy of `PUBLIC_READS`, matched differently, and would drift from it.
  - **Not by the services.** The gateway passes back only `Content-Type`, `Cache-Control` and `ETag`, and it, not the service, knows whether an answer went with a session.
- **Nothing at the front door** (revises ADR 0017). Caddy compresses nothing on either name, and hands each upstream the browser's own `Accept-Encoding` (`transport http { compression off }`). By default, Caddy's transport asks an upstream for gzip when the browser asks for nothing, then unzips the answer itself: the work done twice, and a plain file sent under its gzip copy's ETag.
- **Keycloak's theme files, by Keycloak.** With theme caching on, as in production, Keycloak gzips every file under `/resources/` for a browser that asks, and keeps the result, so its sign-in page's 1.78 MB of stylesheets go as 158 kB. It sends no `Vary: Accept-Encoding` with them, so the front door adds it on `/resources/*`. That is a workaround for Keycloak's omission, at the one place that sets headers for every answer.
- **Never compressed:**
  - **Keycloak's realm pages.** The sign-in form holds the sign-in's own codes in its form address (`session_code`, `execution`, `tab_id`), beside text from the request: the `login_hint`, and the username sent back after a failed sign-in. That is BREACH's case exactly. Keycloak doesn't compress them, nor its JSON (discovery, keys), and the front door doesn't either.
  - **The gateway's sign-in paths, and every answer that depends on the session:** `/login`, `/callback`, `/logout`, `/api/session`, and every signed-in call to a service. On 2026-12-22 none of these answers held a secret beside reflected input (the gateway's bodies are fixed strings; whoami's and the pages service's errors don't quote values). But that would have to be checked again for every service and route, now and later. They are small JSON, so compressing them gains little, and this rule needs no such audit.
- **`Vary: Accept-Encoding`** goes on every answer that can be compressed, whether compressed or not, so a cache never gives one client's encoding to another. Caddy's `file_server` and `encode` add it, the gateway does on every public read, and the front door does on Keycloak's theme files. A compressed answer from the app's server also has an ETag of its own: the copy's, or the file's with the encoding added.
- **Alternatives:**
  - **Everything at the front door** (`encode` on the site's name). One place, but it would compress the session's answers too, unless it kept its own list of public reads (above). It would also compress the script on every request, at a worse ratio than Brotli's at build time: 36.7 kB for gzip at level 6, against Brotli's 32.9 kB.
  - **Brotli on the fly at Caddy.** It needs a plugin, and the app's files that matter are compressed at build time anyway.
  - **Keycloak's theme compressed at the front door,** with Keycloak's own turned off. Caddy's `encode` keeps nothing, so it would compress 1.57 MB of CSS on every sign-in page's first load, and its zstd at the default level is larger than Keycloak's gzip (165,557 bytes against 143,148 for `patternfly.min.css`).
  - **Copies beside published pages, written by the renderer.** Brotli would save about 250 bytes on a page of 2 kB, at the cost of keeping three files in step through every write, removal and rebuild.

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

**Compression** (revision 2026-12-23, #259). Sizes in bytes, sent plain and to a browser that sends `gzip, deflate, br, zstd`, in the local stack from this revision's build. The app's files are the files production serves today, plain; Keycloak's were already gzipped by Keycloak.

| Answer | Plain | To a browser | How |
|---|---|---|---|
| The script, `index-DdwmMfwu.js` | 111,805 | 32,918 | Brotli copy, at build time |
| The stylesheet, `index-Ca1ra-Zr.css` | 17,883 | 3,958 | Brotli copy, at build time |
| The map's land, `land-CAXgITLq.svg` | 17,660 | 5,278 | Brotli copy, at build time |
| `/quakes`, pre-rendered | 6,606 | 1,479 | Brotli copy, at build time |
| `/`, pre-rendered | 1,411 | 437 | Brotli copy, at build time |
| `/about`, a published page | 2,079 | 884 | gzip, per request |
| `/api/pages/published/about` | 355 | 243 | Brotli, at the gateway |
| `/api/quakes/recent?limit=50` | 15,163 | 3,180 | Brotli, at the gateway |
| Keycloak's three stylesheets | 1,777,360 | 157,623 | gzip, by Keycloak, before as after |
| Keycloak's sign-in page | 6,835 | 6,835 | None, on purpose |

Production's longest quake list that day (`/api/quakes/recent?min_magnitude=2.5&limit=500`, 213 quakes) is 63,866 bytes plain and 11,785 with Brotli at the gateway's quality 4 (Node's zlib, below).

**How each encoding compares at build time**, measured with Node 26's zlib, 2026-12-22 (bytes):

| File | Raw | gzip 6 | gzip 9 | Brotli 11 | zstd 3 | zstd 19 |
|---|---|---|---|---|---|---|
| The script | 111,805 | 36,696 | 36,662 | 32,918 | 38,969 | 34,675 |
| The stylesheet | 17,883 | 4,456 | 4,437 | 3,958 | 4,865 | 4,318 |
| The map's land | 17,660 | 5,916 | 5,918 | 5,278 | 6,181 | 5,513 |
| `/quakes` | 6,606 | 1,920 | 1,920 | 1,479 | 1,985 | 1,891 |
| Keycloak's `patternfly.min.css` | 1,569,443 | 142,844 | 139,714 | 102,830 | 165,557 | 107,432 |

Brotli at quality 11 is the smallest for every file, so the build writes it, with gzip for browsers without it. zstd at level 19 is between the two, so the build writes no zstd copy.

**How each compares per request**, production's answers, Node 26's zlib at the servers' levels, 2026-12-22 (bytes):

| Answer | Raw | gzip 5 (Caddy's) | gzip 6 (the gateway's) | Brotli 4 (the gateway's) | zstd 3 |
|---|---|---|---|---|---|
| `/about`, the page | 2,077 | 871 | 871 | 793 | 906 |
| `/api/pages/published/about` | 355 | 267 | 267 | 243 | 269 |
| `/api/quakes/recent?limit=50` | 15,132 | 3,253 | 3,246 | 3,179 | 3,365 |
| `…?min_magnitude=2.5&limit=500`, 213 quakes | 63,866 | 12,026 | 11,875 | 11,785 | 12,292 |

zstd at a speed setting is the largest on each, and Caddy's own encoders agree: `/about` came to 884 bytes gzipped and 943 with zstd in the stack. On the quake lists, Brotli at quality 4 and gzip at 6 are within 3% of each other, either way: in the stack, gzip came out 23 bytes smaller on `limit=50`.

**Caddy 2.11.9 and Keycloak 26.8**, checked 2026-12-22:

| Check | Result |
|---|---|
| `file_server { precompressed br gzip }` with `encode` | The copy is sent for `br` or `gzip`, with its own ETag; `encode` leaves it alone. A file with no copy is compressed per request, its ETag with the encoding added |
| `Vary: Accept-Encoding` | On every answer from `file_server`, and from `encode` whether it compressed or not |
| `encode`'s smallest answer | 512 bytes: a smaller one goes as it is |
| The `path` matcher | Decodes and cleans: `/api/pages/published/%2e%2e/all` isn't matched; `/api/quakes/%72ecent`, `/api/pages//published/x` and `/API/quakes/recent` are |
| `reverse_proxy`'s transport, by default | Asks the upstream for gzip when the browser sends no `Accept-Encoding`, then unzips the answer: the browser got the plain script under its gzip copy's ETag. With `compression off`, the browser's header goes on as sent |
| Keycloak, theme caching on (production, and the stack) | Gzips every file under `/resources/` when asked, kept in `data/tmp/kc-gzip-cache`, with no `Vary`; never its realm pages or its JSON. In `start-dev`, with caching off, it compresses nothing |

**The browser test** (`tools/browser`), 2026-12-22:

| Check | Result |
|---|---|
| The script, the stylesheet, the map, `/`, `/quakes`, `/me`, the admin shell and the not-found page | Brotli for `br` and for a browser's `Accept-Encoding`, gzip for `gzip` (decoding to the plain file), none for no header or `identity`; `Vary: Accept-Encoding` every time; an ETag of its own when compressed |
| `/about`, a published page | gzip for `gzip` or a browser's list; none for `zstd` alone, no header or `identity` |
| `*.br`, `*.gz`, asked for directly | 404 |
| `/api/pages/published/about`, `/api/quakes/recent` | Brotli or gzip, as asked, signed out and signed in; none otherwise; `Vary` every time |
| `/login`, `/callback`, `/logout`, `/healthz`, `/api/session`, and `/api/` answers that need a session, signed out | Never compressed |
| `/api/session`, `/api/whoami/me`, `/api/whoami/notes`, signed in | Never compressed |
| Keycloak's sign-in form, with a `login_hint` | Never compressed; it holds the hint beside `session_code` |
| Keycloak's theme stylesheets | gzip, by Keycloak, for `gzip` or a browser's list; none otherwise; `Vary` every time |

Each setting removed, or widened, fails the test, and each passes again once restored:

| Mutation | What fails |
|---|---|
| The app's server without `precompressed` | The app's files: the script isn't Brotli |
| The app's server without `encode` | The app's files: `/about` isn't gzipped |
| The gateway compressing nothing | Public reads: no `Vary`; signed in, a public read isn't Brotli |
| The front door without the `Vary` on Keycloak's theme | The theme stylesheet has no `Vary` |
| The gateway compressing every answer (a router-wide layer) | Signed in, `/api/session` comes back compressed |
| The front door with `encode zstd gzip` on both names | The app's files (`/about` in zstd), Keycloak's sign-in form compressed, and the signed-in notes compressed |
| The front door's transport left at its default | The app's files: the script's gzip ETag is the plain answer's too |

## Consequences

- **The gateway changes:** the `/api/` prefix, 401 there, and `/api/session`. Its browser test moves from `/whoami/…` to `/api/whoami/…`.
- **Caddy's site block splits by path,** with `rate_limit` before `handle`.
- **A new container,** of the stock Caddy image the proxy already builds on.
- **Pre-rendered files name hashed assets,** so a new app release and the files must agree: #195 decides how.
- **The gateway's paths are reserved** at the root, for the app and for page slugs.
- **TypeScript checks types at build time only;** responses are cast until #48.
- **The app's image carries two compressed copies of each text file** (revision 2026-12-23), about 50 kB more, and the volume keeps the assets' copies with the assets.
- **The gateway compresses public reads** (revision 2026-12-23) with tower-http's compression, so it adds the Brotli and gzip encoders (`brotli`, `flate2`, `async-compression`), which Dependabot follows with the rest.
- **The front door hands each upstream the browser's own `Accept-Encoding`** (revision 2026-12-23): an upstream that compresses is asked only for what the browser accepts, and Caddy never unzips an answer on its way through.
- **Keycloak's missing `Vary` is patched at the front door** (revision 2026-12-23): a workaround, kept until Keycloak sends it with its gzipped theme files; it is harmless once Keycloak does.
- **The rule needs no change for new routes** (revision 2026-12-23). A new public read is compressed, and a new answer that depends on the session isn't, with nothing added anywhere.
- **A public read's ETag** (revision 2026-12-23): a public read that sent a strong ETag would send the same one compressed or not. None sends one today, and the gateway forwards no conditional header on a public read, so nothing relies on it. A service that adds one should get its own ETag per encoding then.

## Open

- **Pre-rendering at publish time:** *Decided in ADR 0019* (#195).
- **`/api/session`'s shape,** decided with the admin area in Stage 1. *Decided (revision 2026-12-17):* under "The admin area is a hint, not a guard".
- **The contracts check** (`tools/contracts/check.sh`) assumes one contract per service folder; the app consumes several. *Decided (revision 2026-12-17):* the app's generated types aren't committed, so the check skips it.
- **Whether `/backchannel-logout` stays reachable through Caddy:** only Keycloak, inside the network, calls it.
- **What is compressed** (#259). *Decided (revision 2026-12-23):* under "Compression: only what is the same for every visitor".
