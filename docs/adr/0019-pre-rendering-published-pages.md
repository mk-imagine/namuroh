# ADR 0019: Pre-rendering published pages

**Status:** Accepted (2026-12-17). Proposed 2026-12-17. **Revised 2026-12-17 by ADR 0020:** the pages service's paths. **Revised 2026-12-18** (proposed and accepted the same day): pre-rendering, the third slice (#199). The published list, how a save reports its render, a re-render on request, the renderer's network, DELETE's answer, and a healthcheck that writes no log line (the pages service and whoami). Revises ADR 0020 (the routes table: DELETE answers 200; two routes added) and resolves its Open item, "Rendering on publish". **Revised 2026-12-19 by ADR 0023:** every file links the site's stylesheet, and none carries a `style` attribute. **Revised 2026-12-20 by ADR 0024:** `/quakes` is pre-rendered as quake watch's shell, and a demonstration's placeholder may later carry options. **Revised 2026-12-30 by ADR 0026:** `/lottery` is pre-rendered with a worked example. **Revised 2026-12-31 by ADR 0024:** `/quakes`' file holds no notice. **Revised 2027-01-01 by ADR 0026** (proposed and accepted the same day): `/lottery`'s file holds placeholders for the cards and the calculator, and its example is for scripts off.
**Spike:** prerender. Results in `spikes/prerender/README.md`.
**Revises:** ADR 0018's Open section, "Pre-rendering at publish time" (#195).

## Context

The Phase 2 plan pre-renders pages, and later blog posts, when they are published: a complete HTML file with the page's own title, description and link-preview tags, returned by the app's server, then taken over by the app (Stage 2, "How a visit is served"). The database stays the source of truth; the files are a cache, rebuilt on publish and at each deploy. ADR 0018 left open who renders, stale asset hashes, the page's data for hydration, where the files live, reserved slugs, trailing slashes, deleted pages and failure. #195's comment adds demonstration shells, placeholders, and whether the running app fetches Markdown or a rendered fragment.

## Decision

**A renderer, `app-render`, built from the app's own source** (`services/app/`, its Dockerfile's `render` target).
- It shares the build stage with the app's server image, so both come from one commit and are released together (`tools/release/images.json`: same context and paths). They agree on components, template and asset names by construction.
- Node (`node:26-trixie-slim`, pinned by digest) runs `render/server.ts` and the server-side bundle, built with `ssr.noExternal` so it needs no `node_modules`.
- **It is the only writer of the published files, and holds no page data.** `POST /render/{slug}` reads `GET /published/{slug}` from the pages service and writes the file, or removes it on 404. `POST /rebuild` writes every published page and removes files for any other address. Requests run one at a time, in order, so a rebuild's older copy never overwrites a newer publish.
- Internal only: no route through Caddy. A caller can only ask it to bring a file up to date, so it checks no token. It reads only the pages service's public reads: no database session.
- It rebuilds at start (each deploy, and an empty volume after a VM rebuild or restore), retrying until the pages service answers, and every 10 minutes.
- **Why not the others:**
  - **The pages service rendering:** its image would rebuild with every app change and carry front-end dependencies, and the Rust blog couldn't reuse it.
  - **A one-shot job:** only the deployer could start it, so nothing would render on publish.
  - **The app's own container:** it stays Caddy's stock image (ADR 0018).

**Asset hashes: old releases' assets are kept on the volume.**
- At start, the renderer copies its release's `assets/` into the volume, then re-renders every page.
- The app's server serves `/assets/*` from its image, else from the volume.
- So any file names a script that exists, whichever release wrote it and whichever serves it. Deploys need no order between the two, and a failed re-render leaves working files.
- Kept assets are removed after 30 days, never the current release's, and only after a successful rebuild.
- **Why not:**
  - **Re-rendering before the new server starts:** a window where files and server disagree, and the app's deploy waits on the pages service.
  - **A directory per release:** a release ID in both images, and the same wait.
  - **Stable entry names:** no immutable caching, and old markup still meets new code.

**The page's data travels in its file.**
- Each page's file carries the page as `<script type="application/json" id="page-data">`, with `<` written `<`. It isn't run, so the CSP allows it. The not-found file carries `<script type="application/json" id="page-missing">`.
- The app's first render uses it, with no fetch.
- **Once running, the app fetches a page's Markdown** (`GET /api/pages/published/{slug}`) and renders it with the same components as the renderer, so the two can't drift. This costs marked in the browser: the script is 27 kB gzipped, against 8.6 kB without it.
- **Why not pre-rendered fragments:** two render paths in the browser (injected HTML, and demonstrations mounted into it by query), and a service's HTML put straight into the page.

**Every file links the site's stylesheet, and carries no inline style** (ADR 0023).
- The stylesheet's `<link>` comes from Vite's built `index.html`, the template every file is rendered from, so the app's own routes, the shell, the not-found file and each published page link the same hashed file. The kept assets (above) cover an older release's stylesheet too.
- No component rendered on the server uses Preact's `style` prop: it would be written as a `style` attribute, which the CSP refuses. Dynamic styles are set after hydration, through the CSSOM, or by classes.
- `renderDocument` refuses a document whose template links no stylesheet, or whose HTML has a `style` attribute, so neither the build nor the renderer writes one.

**Markdown is rendered to Preact elements.**
- marked tokenizes; the app maps tokens to elements.
- Raw HTML is shown as text. Links other than `http:`, `https:`, `mailto:`, same-site and `#` are shown as text.
- The page's title is its `h1`; Markdown headings start at `h2`.
- **A demonstration's placeholder** is a fenced block, ` ```demo quakes``` `. In the file it is an empty slot with a loading indicator; in the browser the app mounts the demonstration's component there. It may later carry options, named as the demonstration's own address names them, such as ` ```demo quakes region=japan min_magnitude=4.5 limit=5``` ` (revision 2026-12-20, ADR 0024).
- **Demonstration routes** (`/quakes`, `/lottery`) are pre-rendered when the app's image is built, by the same function: title, description, the lottery's notice and a loading indicator. `/quakes` is (revision 2026-12-20, ADR 0024; without its notice since 2026-12-31): its file holds the filters (disabled), the map's outline and placeholder rows, and a note for scripts off. `/lottery` is too (revision 2026-12-30, ADR 0026): its file holds the notice, placeholders for the cards and the calculator, the choices (disabled) and, for scripts off, a whole worked example, Powerball at $1 billion, whose numbers change about once a year (revision 2027-01-01, ADR 0026).

**The files live on a Docker volume, `published`.**
- The renderer mounts it read-write at `/published`; the app's server mounts it read-only at `/srv/_published`.
- Pages are `pages/{slug}.html`, each written beside its old copy and renamed over it, so Caddy never serves half a file.
- The app's server tries, in order: the image's own files (`{path}`, `{path}/index.html`), then `/_published/pages{path}.html`. Anything else is the not-found page with 404. `/_published/*` itself answers 404.
- **Not backed up:** it's a cache of the pages service's schema, which is. After a restore or a VM rebuild, the renderer's start-up rebuild refills it.
- **Why not:**
  - **The database:** Caddy can't serve from it.
  - **Object storage:** credentials, and a hop per visit.
  - **Built into the image:** each publish would need a release.

**Reserved slugs: one list, in the pages contract.**
- `contracts/pages`' `Slug`: pattern `^[a-z0-9]+(?:-[a-z0-9]+)*$`, at most 64 characters, one path segment, and `not.enum` naming the app's routes (`admin`, `me`, `quakes`, `lottery`), the gateway's paths (`api`, `login`, `callback`, `logout`, `backchannel-logout`, `healthz`) and the app's server's own (`assets`).
- **The pages service** refuses them with 400.
- **The app's build** fails unless the list covers its routes, the gateway's paths and its server's own (`check-reserved`), so a new route can't ship while a page could take its address.
- **The renderer** refuses them too (422).
- The image's files come before the volume, and the front door routes the gateway's paths first, so a slip is harmless.

**One address per page: no trailing slash.** The app's server redirects `/{path}/` to `/{path}` with 308, keeping the query. Each file also has a canonical link and `og:url`, from the site's origin.

**Deleted and unpublished pages:** the pages service calls the renderer, which finds the page gone and removes its file, so the address returns 404. Each rebuild also removes files for pages no longer published.

**Publishing saves first, then renders.**
- After its commit, the pages service calls `POST /render/{slug}` (both slugs on a rename), with a 5 s timeout.
- It answers with `rendered`, true or false, and never fails the save on a render failure. The admin area shows `false`.
- The renderer's next rebuild (at start, or within 10 minutes) repairs the file. Until then, a new page's address returns 404, and an edited page shows its old content.
- **Why not fail the publish:** the renderer would become a hard dependency of editing, and the save and the file can't be written atomically anyway.

**Link previews:** each file has `<title>`, `description`, `og:site_name`, `og:type` (`article` for pages), `og:title`, `og:description`, `og:url`, `twitter:card` and the canonical link, all in the HTML with no script run.

## Evidence

The prerender spike, 2026-12-17 (namurim, arm64): 14 of 14 checks, with a pages stand-in, the renderer and the app's server.

| Check | Result |
|---|---|
| `/cv` read as LinkedIn's bot does, with no script run | 200; own title, description, Open Graph tags and canonical link; the content in the HTML; `<script>` in the Markdown shown as text |
| `/cv` with scripts on | Hydrated from the embedded data with no fetch; no node removed; no console or CSP error |
| A move from `/cv` to `/about` | No document; one fetch of the Markdown; the result identical to `/about`'s pre-rendered HTML |
| `/cv/` | 308 to `/cv` |
| `admin`, `quakes`, `login`, `api`, `assets` | Refused by the pages service (400) and the renderer (422) |
| A deleted page; a stale file on the volume | 404; the stale file removed by the next rebuild |
| The renderer down, a page published | Saved, `rendered: false`, the address 404; repaired by the renderer's start |
| The app's server redeployed as a new release, the renderer still old | Old files name the old script, served from the volume: hydrated |
| The renderer redeployed too | Every page re-rendered with the new script; the old one still served |

Mutation checks:
- Without the kept assets, a page rendered by the previous release never hydrates.
- An unreserved app route fails the app's build.

## Consequences

- **A new container,** `app-render`, of Node's image plus 0.4 MB, released with the app from the same commit. `images.json` needs a build target for it.
- **A new volume,** `published`, outside backups and the drill's fingerprint. A restore needs nothing for it.
- **The app's Caddyfile** gains the volume in `try_files`, the asset fallback, the trailing-slash redirect and `/_published` as a 404.
- **The app's script grows** to about 27 kB gzipped, with marked.
- **The pages contract owns the reserved list;** adding an app route means adding it there in the same PR.
- **The blog** (Rust) can use the same renderer: it calls `POST /render/...` and serves a public read. The renderer needs a route per kind of content.
- **No code splitting needed:** kept assets already cover a lazily loaded chunk from an older release.

## Open

- The renderer's memory on the VM, unmeasured.
- Whether `/` becomes a page (a reserved slug such as `home`, rendered to the address `/`).
- A sitemap, written by the renderer at each rebuild.
- Rendering time with many pages: the site has a handful.

## Revision 2026-12-18: pre-rendering, the third slice (#199)

### Context

The third slice builds the renderer this ADR decided, and the pages service's side of it. ADR 0020's Open section left two things for it: the renderer's `POST /rebuild` needs a list of published pages it can read without a token, and the PUT and DELETE handlers need to call `POST /render/{slug}` after their commit and say whether it worked. Building it raised five more, and a healthcheck fix (6):

1. How the list holds more pages than one answer (`MAX_PAGES`, 200, is the admin list's cap).
2. How DELETE, whose 204 has no body, reports `rendered`.
3. How the admin area renders again a save that wasn't rendered.
4. How "internal only" is enforced: every container in the project shares one network today.
5. Whether the list is a public read through the gateway too.

### Decision

**1. The list: `GET /published`, public (`security: []`), a page of 200 at a time, by slug.**
- Answers `PublishedList`: `pages`, each `{slug, updated_at}`, at most 200, and `next`, the last slug, when more follow. `GET /published?after={next}` gives the next page; `after` must be a `Slug`, else 400. Drafts are never listed. `Cache-Control: no-cache`. HEAD too.
- The service serves it without reading any token, as `GET /published/{slug}`; the conformance suite checks it as a public operation from the contract.
- **Keyset paging, not a cap:** a rebuild removes the file of every page the list doesn't name, so a list cut at 200 would unpublish the 201st page's file at each rebuild. One more row is fetched to know whether more follow, so a full page costs no second query. The query is two statements, from the start and after a slug, since Oracle's `''` is null and `slug > null` matches nothing.
- **`updated_at` lets the renderer skip work:** it remembers the version it wrote for each page, so a rebuild re-renders only a page that changed since, or whose file is missing. At start it remembers nothing, so a new release re-renders every page with its own template and assets.
- **Why not the alternatives:**
  - *The admin list, `GET /all`:* it needs the admin group's token, and the renderer holds none (this ADR).
  - *A cap with no paging:* safe only while the site has under 200 pages, and the failure (published pages' files removed every 10 minutes) is silent.
  - *Full pages in the list:* a rebuild every 10 minutes would read every page's Markdown, up to 200,000 characters each, to re-render what hasn't changed.
- **Recommended:** keyset paging as above.

**2. A save reports its render in its answer; DELETE answers 200 with a body.**
- PUT's 200 and 201 answer the page with `rendered`, true or false: an optional field of `PageRecord`, which GET's answer doesn't carry.
- **DELETE answers 200 with `{"rendered": …}`** (the shape `Rendered`), not 204.
- `rendered` is true when the renderer answered 200: the page's file written for a published page, or removed for a draft or a deleted one. False when it refused, failed, or didn't answer within 5 s. **The save stands either way;** the renderer's next rebuild, at its start or within 10 minutes, repairs the file.
- The service calls the renderer for every successful create, replace and delete, drafts included, so an unpublish removes the file; never for a refused write (400, 403, 404, 412, 428).
- **Why a body for DELETE, not a header:**
  - *A header* (`Rendered: false` on the 204): the gateway forwards back only `Content-Type`, `Cache-Control` and `ETag` (ADR 0020's revision, item 5), so it would need a new entry in that allowlist, a gateway release, and a revision of ADR 0006. A body needs nothing of the gateway.
  - The contract describes it as a shape, so the app's generated types cover it, as they do PUT's.
  - The cost: 204 becomes 200, a change for any client that checks for 204 exactly. The app treats any 2xx as success, and the conformance suite reads statuses from the contract; there is no other client.
- **Recommended:** the body, 200. *Alternative:* the header, with the gateway's allowlist widened.

**3. A render on request: `POST /all/{slug}/render`, for the admin group.**
- Asks the renderer to bring the page's file up to date, as every save does, and answers `{"rendered": …}`. It changes no page and no version; 400 for a bad slug, 401 and 403 from the token check.
- The admin area's editor shows, after each save or delete, whether the page was rendered. If it wasn't, it says the address shows the old version, or not found, until the renderer's rebuild within 10 minutes, and offers **Render it now**, which calls this route. A delete that wasn't rendered stays on the editor to say so.
- **Why not saving again:** a save writes a new version (ADR 0020: `updated_at` moves on), which any other open tab would then meet as a 412, and it needs the current ETag.
- **Recommended:** the route. *Alternative:* no button, and the 10-minute rebuild alone.

**4. The renderer's reachability: a network of its own, `render`, internal, with the pages service alone.**
- `app-render` is on `render` only; the pages service is on `render` and the project's `default`, where the gateway reaches it. Both compose files.
- So nothing on `default` (the front door, the app's server, the gateway, Keycloak, whoami, Redis) can resolve or reach `app-render`, and the front door has no route to it. `internal: true` also gives the renderer no way out: it reaches the pages service and nothing else.
- No port is published, and it checks no token: a caller can only ask it to bring a file up to date from the pages service's public reads.
- The deployer's allowlist already accepts an internal bridge network (`internal` is on its list); its metadata check runs on each of the project's networks, `render` included.
- **Why not the alternatives:**
  - *The shared network, internal by convention:* every container could call `POST /rebuild` in a loop, or render on its behalf.
  - *A shared secret between the pages service and the renderer:* a new secret in Vault, the release's compose file and the drill, for what a network gives with none.
- **Recommended:** the internal network.

**5. `GET /published` is not a public read through the gateway.**
- `PUBLIC_READS` stays `pages=/published/*`, whose `*` is one non-empty segment, so `/api/pages/published` is 401 signed out. Signed in, the gateway forwards it, and the service answers it to anyone anyway.
- Browsers don't need it: the app fetches one page at a time, and the renderer reads the list from inside the network. Exposing it would add a way to enumerate the site with no use, before a sitemap (Open) decides how the site lists itself.
- **Recommended:** not public through the gateway. *Alternative:* add `pages=/published` to `PUBLIC_READS` when a client needs it.

**6. The healthcheck asks a liveness listener on the loopback, never a contract route; the pages service and whoami alike.**
- Found in production on 2026-12-18: the pages service's healthcheck, every 2 s, sent `GET /all` with no token, and each probe logged an INFO "refused a request", about 37,000 lines a day, which pushes real logs out of Docker's rotation (10 MB × 5 files). whoami's did the same with `GET /me`.
- Each service now also listens on `127.0.0.1:8081`, which answers `200 ok` while its main server is listening and 503 otherwise, and logs nothing. The `healthcheck` argument asks it. Bound to the loopback, it is reachable only inside the container: not by the gateway, the front door or any other container, and it is outside the contract.
- **A refused request is still logged at INFO,** as before. The tests check both: a probe writes no log line, and an unauthenticated `GET /all` (or `GET /me`) writes exactly one.
- The gateway's `/healthz` and the renderer's are unaffected: the gateway's logs only when Redis fails, and the renderer's logs nothing and is on the internal network.
- **Why not the alternatives:**
  - *Logging a 401 at DEBUG:* real refused requests would vanish from the logs.
  - *A health route on the main port:* reachable from the project's network, and the gateway would forward it unless it were filtered there too.
  - *Skipping the log for requests from 127.0.0.1:* a rule in the token check that a proxy in front could defeat, and harder to test.
- **Recommended:** the loopback listener, as above.

**Also decided while building:**
- **The volume's ownership:** the renderer runs as `node` (uid 1000) and writes the volume; the app's server, Caddy as `nobody`, mounts it read-only. A new named volume takes its mount point's owner from the first container that mounts it, so both images make their mount point uid 1000's (`/published` in the renderer's, `/srv/_published` in the app's), and the order the deployer starts them in doesn't matter. Files are 0644.
- **Kept assets' time:** at each rebuild the renderer stamps its release's assets with the time, so "removed after 30 days" counts from when a release was last current, not from when its assets were first copied. A release that ran 60 days keeps its assets 30 days after it's replaced.
- **Every replacement in the template is a function,** so a `$&` or `$'` in a page's title or text is written as is, never read as a replacement pattern.
- **The not-found file has no Open Graph tags,** and the build's routes have no canonical link or `og:url`: the app's build doesn't know the site's origin. Only the renderer, given `SITE_ORIGIN`, writes them.
- **The renderer's health** is 200 once its first rebuild is done, so a deploy waits until the new release has written every page, with its 60 retries; it depends on the pages service being healthy.
- **The release:** `images.json` gains `app-render`, the app's context and paths with `"target": "render"`, so the two are always released together; the release workflow passes `target` to the build.
- **Nothing is published in production by this slice.** The `about` seed stays a draft; publishing real content is the owner's step once this slice runs.

### Evidence

- **The browser test** (`tools/browser/test.sh`), from empty: 22, 1 and 7 tests pass (before a restart, with the renderer stopped, after), plus its shell checks: the volume holds the published pages' files and this release's assets and no draft's; the renderer answers nothing on the project's network (curl 000) and the front door has no route to it (404 for `POST /render/about` and `/rebuild`); the pages service reaches it and it reaches nothing else; with its volume emptied, a restart writes `/about` again (200) and nothing for an unpublished page (404).
- **Mutations, each caught:** rendering before the commit (2 unit tests); a failed render failing the save (1); the app's server without the volume's fallback (2 browser tests); no embedded page data (2); a health probe logged (1 unit test); the renderer not removing a file on 404 (browser test and the volume check: an unpublished and a deleted page's files still served); the renderer also on the project's network (the reachability checks: "answers on the project's network", "reaches the gateway").
- **Conformance:** the pages service 221 passed, whoami 85 passed and 6 skipped, neither log holding any token the suite sent, after the liveness change.
- **The renderer's footprint:** the image is `node:26-trixie-slim` plus about 0.4 MB, 391 MB; about 50 MiB of memory idle, measured locally.

### Consequences

- **A new container, network and volume** in production: `app-render`, `render` and `published`. No new secret, Vault entry or grant. The deploy order is unchanged: the app's server may start before the renderer, since the volume's files name assets the volume keeps.
- **DELETE's answer is 200,** not 204, with a body.
- **A deploy waits for the renderer's first rebuild.** With a handful of pages, seconds; a renderer that can't rebuild fails the deploy after its retries, as any unhealthy service does.
- **Between a failed render and the next rebuild,** up to 10 minutes, a new page's address answers 404, an edited page shows its old version, and a deleted or unpublished page's file is still served. The editor says so.
- **The pages service now depends on `RENDER_URL`** at start; the conformance suite and the database tests run it with no renderer, and every save answers `rendered: false` there.

### Open

- The renderer's memory on the VM (measured locally: about 50 MiB idle); no `mem_limit` is set.
- A sitemap, and whether `/` becomes a page, as before.
