# tools

Tools that run in CI or the deploy, not as services. Layout: ADR 0012.

- `migrate/`: the migration runner (ADR 0003).
- `fixtures/`: local data that production must never hold, run after the migrations by `compose.yaml`'s `fixtures` (the local stack and the tests): it publishes the migrations' draft page; and `quakes_feed.py`, the stand-in for USGS's feed that `compose.yaml`'s `quakes-feed` runs, so nothing local or in CI fetches USGS. No release image or compose file holds it; `migrate/apply-check.sh` fails if the migrations alone publish a page.
- `contracts/`: the contracts check (ADR 0008), which validates every contract and fails when a service's committed generated types are stale. Each service generates its types in its own Dockerfile.
- `conformance/`: the conformance suite every service passes in CI (#37): ADR 0007's token checks and ADR 0008's body checks, black box.
- `browser/`: the browser test (#34): Playwright uses the app (ADR 0018), signs in through Caddy and the gateway over HTTPS, reads a public page, quake watch's public list and the lottery calculator's five public reads, uses quake watch's screen and its filters, and the lottery calculator's and its choices, with scripts on and off (ADR 0026: a visitor's other income stays out of the address, and the worked example in the page's file is the live answers), uses whoami, the pages service and the admin area, survives a restart, and signs out; pages are pre-rendered as they're published, a direct visit gets the page's own file with its title and Open Graph tags, and the renderer is reachable from the pages service alone (ADR 0019); it also checks the app's pre-rendered files, hydration, headers and 404s, the seal and the favicons, the 401s under `/api/`, that no service's log holds a value from a query, and Caddy's redirects, HSTS and rate limits (#35, #36).
- `keycloak-driver/`: keeps Keycloak's Oracle driver at the version Keycloak names (ADR 0016): a CI check, and the update Dependabot's Keycloak PRs get.
- `dependabot/`: the check that `.github/dependabot.yml` lists every manifest's folder (ADR 0016), so a new service's pins get their PRs.
- `release/`: releasing images after a merge to `main` (#91, ADR 0011): which images changed, signing their digests with cosign, and verifying them.
- `quakes-map/`: draws quake watch's land, `services/app/src/quakes/land.svg`, from Natural Earth's 1:110m land (public domain), in Docker (ADR 0024): `tools/quakes-map/land.sh`. Run only to change the map; the file is committed.
- `seal/`: draws the site's seal, 나무로인 carved in a red field (ADR 0023), and writes it for the top bar (`services/app/src/seal-drawing.ts`) and as the favicons (`favicon.svg`, `favicon.ico`): `python3 tools/seal/draw.py`, standard library only. Run only to redraw the seal or after its tokens change; the files are committed.
- `stack.sh`: starts and stops the local stack (`compose.yaml`), every service in it.
