# ADR 0019: Pre-rendering published pages

**Status:** Accepted (2026-12-17). Proposed 2026-12-17. **Revised 2026-12-17 by ADR 0020:** the pages service's paths.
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

**Markdown is rendered to Preact elements.**
- marked tokenizes; the app maps tokens to elements.
- Raw HTML is shown as text. Links other than `http:`, `https:`, `mailto:`, same-site and `#` are shown as text.
- The page's title is its `h1`; Markdown headings start at `h2`.
- **A demonstration's placeholder** is a fenced block, ` ```demo quakes``` `. In the file it is an empty slot with a loading indicator; in the browser the app mounts the demonstration's component there.
- **Demonstration routes** (`/quakes`, `/lottery`) are pre-rendered when the app's image is built, by the same function: title, description, notice and a loading indicator.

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
