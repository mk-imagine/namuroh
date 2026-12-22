# Spike: pre-rendering pages when published (#195)

> **Archived.** This spike's code is under the tag `archive/spike-prerender` (`git checkout archive/spike-prerender`), and isn't reused in v2. The Run steps below need that checkout.

**Status:** Run 2026-12-17 on namurim (arm64, rootless Docker). Every check passes: 14 of 14, in six phases. Not carried into Stage 1 or 2 as code; the ADR decides from it.
**Issue:** #195 (Phase 2, Stage 0), on ADR 0018's open points. Builds on `spikes/spa-serving/`.

## The question

A page published by the pages service (Stage 2) becomes a complete HTML file the app's Caddy returns for its address, then the app takes over. ADR 0018 leaves open: who renders, stale asset hashes after a new release, the page's data for hydration, where the files live, reserved slugs, trailing slashes, deleted pages, and what a failed render does.

## What it is

- `contract/contract.json` stands in for `contracts/pages`: `Slug` (pattern, length, reserved list) and `Page`.
- `pages/`, the pages service's stand-in (Node 26, `node:http`, in memory): `GET /pages`, `GET`, `PUT` and `DELETE /pages/{slug}`. `PUT` and `DELETE` save, then call the renderer, and answer `{slug, rendered}`.
- `app/`, the spa-serving app, trimmed (no gateway, no whoami), plus:
  - `src/markdown.tsx`: Markdown to Preact elements. marked 18.4.2 only tokenizes, so raw HTML stays text. A ` ```demo quakes``` ` fence is a demonstration's slot, with a loading indicator.
  - `src/pages/page.tsx`: the `/:slug` route. Its first render takes the page from the file's `<script type="application/json" id="page-data">`; later moves fetch the Markdown from `/api/pages/pages/{slug}` and render it with the same components.
  - `src/prerender.tsx`: `renderDocument`, which builds the whole document: title, description, canonical link, Open Graph tags and the embedded data. Both the build (`prerender.mjs`: `/`, `/quakes`, 404, the shell) and the renderer use it.
  - `render/server.ts`, the renderer, the `render` target of the same Dockerfile. It's the only writer of the published volume. It holds no page data: `POST /render/{slug}` reads the page from the pages service, then writes the file or removes it. `POST /rebuild` writes every page and removes stale files. It rebuilds at start and every 10 minutes. Requests run one at a time, in order.
  - `check-reserved.ts`, run in the build: it fails if any of the app's routes, the gateway's paths or the server's own paths isn't reserved in the contract.
  - `Caddyfile`: the image's files first, then the volume, mounted read-only at `/srv/_published`. A trailing slash is redirected (308).
- `compose.yaml`: the three services and the `published` volume. `test_prerender.py` runs in `tools/browser`'s image. `run.sh` runs both, from empty.

## Run

```sh
spikes/prerender/run.sh                  # about 2 minutes from cold; KEEP=1 leaves it up
KEEP_ASSETS=0 spikes/prerender/run.sh    # the mutation: phase b fails
```

## Results

`run.sh`, 2026-12-17:

```
--- phase a
test_a_publish PASSED
test_a_preview_without_javascript PASSED
test_a_hydrates_in_place PASSED
test_a_move_in_app_renders_the_same PASSED
test_a_trailing_slash_redirects PASSED
test_a_reserved_slug_refused PASSED
test_a_demonstration_shell PASSED
test_a_deleted_page_is_a_real_404 PASSED
test_a_volume_is_not_an_address PASSED
--- phase stale
test_stale_file_removed_by_rebuild PASSED
--- phase down
test_down_publish_saves_without_rendering PASSED
--- phase up
test_up_start_repairs PASSED
v1's script: /assets/index-tzbipvl2.js
--- phase b
test_b_old_files_still_work PASSED
--- phase c
test_c_rerendered_on_deploy PASSED
```

| Check | Result |
|---|---|
| Preview, as LinkedIn's bot reads it (no script) | 200; title `CV · namuroh`; `description`, `og:title`, `og:description`, `og:type` `article`, `og:url` and the canonical link; the content in the HTML |
| Untrusted Markdown | `<script>` in the Markdown is shown as text. A `javascript:` link is shown as its text, with no link |
| Demonstration slot | In the file: an empty slot with "Loading quakes…". After hydration, the component |
| Hydration | From the embedded JSON, with no fetch. No `#page` node removed; no console or CSP error |
| An in-app move (`/cv` to `/about`) | No document requested; one fetch of the Markdown. `#page`'s HTML is identical to the pre-rendered file's |
| `/cv/`, `/cv/?ref=x` | 308 to `/cv`, `/cv?ref=x` |
| Reserved slugs (`admin`, `quakes`, `login`, `api`, `assets`) and bad ones (`Bad_Slug`, `a--b`) | The pages service answers 400; the renderer answers 422 to `admin` and `quakes`; `/quakes` is still the app's shell |
| A deleted page | Its file is removed; 404 with the not-found page, which the app then hydrates |
| A stale file on the volume | Served until the next rebuild, then 404 |
| `/_published/...`, `/404.html`, `/_shell.html` | 404 |
| The renderer down, a page published | Saved, and the answer says `rendered: false`; the address answers 404. Pages already published are still served |
| The renderer back | Its start-up rebuild writes the file: 200 |
| **b:** the app's server is v2 and the renderer still v1 | `/cv` names v1's script, which the v2 image doesn't have. The volume does: 200, hydrated, "release v1" |
| **c:** the renderer is v2 too | Re-rendered at its start: `/cv` names v2's script. v1's script is still served |

**Mutation checks**, each made on purpose:
- `KEEP_ASSETS=0` (the renderer doesn't keep old releases' assets): phase b fails, because the old file's script is missing and the page never hydrates.
- An app route, `blog`, added without reserving it in the contract: the build fails with `check-reserved: not reserved in the pages contract: blog`.

**Sizes.** The renderer's image is `node:26-trixie-slim` plus 0.4 MB. Its server-side bundle (128 kB) carries its own dependencies, so it needs no `node_modules`. The app's script is 83 kB, 27.0 kB gzipped, against 8.6 kB without Markdown: most of the difference is marked, now in the browser.

**Found on the way:**
- **Pre-rendering overwrites Vite's `dist/index.html`**, so a renderer that reads it fills the home page, not the template. The build keeps the bare template as `template.html`, outside what Caddy serves.
- **`/404` matched `/:slug`,** so the not-found file rendered "Loading…", and the browser fetched before showing "Not found". The file now carries a `page-missing` marker, so the first render matches it.
- **`http://app:8080` failed in Chromium** with `ERR_SSL_PROTOCOL_ERROR`. `.app` is on Chromium's HSTS preload list, so the bare name `app` is forced to HTTPS. The spike uses the alias `namuroh.test`.

## What it doesn't cover

- The real pages service's token checks, database, drafts and contract server. That is Stage 2.
- The front door and the gateway. Here the app's Caddyfile proxies `/api/pages/*` itself, as a stand-in.
- Concurrent publishes under load, and how long rendering many pages takes. The site has a handful of pages.
- The deployer's real order and allowlist. Named volumes are already allowed (`deploy/deployer/test_plan.py`).
