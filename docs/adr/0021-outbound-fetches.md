# ADR 0021: Fetching outside data from production

**Status:** Accepted (2026-12-19). Proposed 2026-12-18. **Revised 2026-12-22 by ADR 0025:** New York's open data, considered and dropped; the California Lottery's stopgap, behind its switch, off by default, stopped at its first refusal, block or failed validation; and the egress allow list before the stopgap is first switched on. **Revised 2026-12-31 by ADR 0025** (accepted 2027-01-01): a daily job at a fixed hour, counted from its last try; and what the stopgap's spike read (#201). **Revised 2027-01-01** (proposed and accepted the same day): the egress allow list, decided: a proxy for each outside source, and the firewall's rules for containers (#201).
**Spike:** the quakes spike, Stage 3's Stage 0 questions. Results in `spikes/quakes/README.md`; its code is under the tag `archive/spike-quakes`. Research on #196 (2026-12-17).

## Context

Quake watch (Stage 3) and the lottery calculator (Stage 4) are the first services to call the internet from production (#196). Until now nothing on the VM did, apart from the platform's own: Keycloak, OCI's APIs and image pulls. A fetch from production fails in ways nothing else here does: the source is down, slow, rate-limits us, changes its format, or changes its terms. The plan's rule (Stage 0) is that an outage or a changed page makes the data stale, never the page broken.

The firewall blocks only the metadata endpoint for the VM's containers today (#196), so nothing on the network limits where a service may connect.

## Decision

**Each fetch is a job inside its service,** on a timer (tokio's `interval` in Rust; the language's equivalent elsewhere), not a separate container or the host's timer. It:
- runs one at a time: the loop awaits each run before the next tick, and missed ticks are skipped, never bunched;
- writes under a lock on its state row (`SELECT … FOR UPDATE NOWAIT`), so a second instance of the service, as in an overlapping deploy (#65), skips instead of writing twice;
- waits, at start, until its interval has passed since the stored "as of" time, so a deploy or a restart doesn't fetch early. A daily job may instead run at a fixed hour, when its source changes at one: it's due when the last such hour is later than its last try, stored before the first request, so a failed run isn't repeated that day either (revision 2026-12-31, ADR 0025). The lottery's stopgap does;
- on SIGTERM, drops a fetch in flight and finishes a write it has started, within Docker's 10 s;
- holds one database session of its own, beside the requests' (ADR 0010: a service with a job takes one more for it).

**Each attempt:**
- connects within 5 s, and finishes within 30 s;
- sends `User-Agent: namuroh-<service>/<version> (+https://namuroh.com)`, naming no person;
- sends `If-Modified-Since` with the last `Last-Modified` the source gave, and `If-None-Match` with its last `ETag` if it gives one. A 304 is a success: the data is confirmed current, and nothing else changes;
- accepts gzip;
- reads at most a size cap per source (5 MiB for USGS's day feed, which is about 36 KB, 5.6 KB gzipped).

**Retries,** within one run:
- at most 3 attempts in all;
- only on a network error, a timeout, a 5xx or a 429. Any other status, and a body that fails validation, ends the run at once: waiting won't fix them;
- backoff of 2 s, then 4 s, each times a random 0.5–1.5;
- `Retry-After` in seconds is honored up to 60 s; a longer one ends the run, and the next run tries again;
- never more often than the source's own cache window (USGS: `max-age=60`). A run's interval is the schedule; retries don't add runs.

**Validation, then the write:**
- the body is checked against a JSON Schema of what the service reads from it (`feed.schema.json`), open like the contracts, before anything is written. A body that breaks it is refused whole: no partial writes;
- a good fetch is written in one transaction: the rows upserted by the source's own ID, then old rows deleted, then the state row;
- cleanup runs only after a good fetch. A failed one deletes nothing, so the last good data stays, however long the source is down.

**The state row,** one per source, in the service's own schema:
- `checked_ms`: when the data was last confirmed current (a good fetch or a 304). Reads return it as `as_of`, and the page shows it;
- `fetched_ms`, the source's own timestamp (`generated_ms` for USGS), and `last_modified` (or the ETag) for the next conditional request;
- `failures` in a row, and the `last_error`, for the alarm and for whoever looks.

Pages read only the database, never the source: a reader's request never waits on an outside fetch.

**Alarms on staleness, not on single failures:**
- the data older than its source's limit: USGS 2 h (8 missed runs at 15 minutes); the lottery 36 h, while its stopgap's switch is on (revision 2026-12-22, ADR 0025);
- or 3 failed validations in a row: the source changed its format, which waiting won't fix.
- **The lottery's stopgap is stricter** (revision 2026-12-22, ADR 0025): it stops at its first refusal (any 4xx, a 429 included, which isn't retried), block or failed validation, keeps the last good data, and raises an alarm at once. It stays stopped until a person clears it. The lottery deletes no draws.

How the alarm reads them (a metric each service publishes, or a check like the backup's freshness check, ADR 0009) is decided with the first service's slice.

**Each source's terms, robots.txt and license are recorded with the date checked, before its first fetch,** in the service's README, and checked again yearly or when the source's site changes:

| Source | Checked | robots.txt | License, credit | Rate rules |
|---|---|---|---|---|
| USGS, `earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_day.geojson` | 2026-12-18 | None: `/robots.txt` answers 404 (RFC 9309: no restrictions) | "USGS-authored or produced data and information are considered to be in the U.S. Public Domain"; credit asked: "U.S. Geological Survey" (usgs.gov, Copyrights and Credits) | None published. The feed's page says "Updated every minute" and links a "Feed Life Cycle Policy" (`/earthquakes/feed/policy.php`) that answers 404. Responses carry `cache-control: public, max-age=60`, through CloudFront |
| California Lottery, the JSON its own pages load (`/api/DrawGameApi/...`) | The terms 2026-12-17 (#196); robots.txt and the JSON 2026-12-31 | Doesn't exclude `/api/` | Terms of service forbid automated use (§12, §16) | None read. The stopgap (revision 2026-12-22, ADR 0025): once a day, behind a switch off by default, recorded as against the terms; stopped at its first refusal, block or failed validation. It sends no `ETag` and no `Last-Modified` (revision 2026-12-31, ADR 0025) |
| New York's open data, `data.ny.gov` (Powerball `d6yy-54nr`, Mega Millions `5xaw-6ayf`) | 2026-12-20, the terms alone (#201) | Not read: the research stopped at the terms | The OPEN-NY Terms of Use grant a "non-exclusive, revocable license"; no attribution required. The terms also bar access "by using an automated device, script, bot, spider, crawler or scraper", under a section its own preamble scopes to public comments and uploads | **Considered and dropped** (revision 2026-12-22, ADR 0025): whether that clause covers reading the API was left unconfirmed, with no request sent. Nothing is fetched from it |

**Egress** (revision 2027-01-01, #201): each service that fetches outside data asks its one source through a proxy of its own, and the firewall on the VM opens port 443 to those proxies, the front door and the deployer's tools alone. It takes both: a firewall rule knows addresses and ports, and a source is known by its name, whose addresses change.
- **A proxy for each source** (`services/egress`): Caddy's stock image with a short config, named for the one service that asks it, on an internal network that only the two share. It passes on a GET of the listed paths to its one host, over HTTPS, the certificate checked against the host's name. It answers anything else itself, with a 403, `egress: not allowed`. What the source answers reaches the service as it came, its status among it.
- **The firewall's rules** join the metadata endpoint's in `DOCKER-USER` (ADR 0013), written by the same script, `infra/host/metadata-block.sh`. From Docker's networks to the outside they allow:
  - the database's port, 1521, from any network;
  - port 443 from the front door's own network, for its certificates, and from the proxies', whose addresses production's compose file sets;
  - port 443 from Docker's default bridge, where the deployer's tools ask the registry.
- **The deployer checks it at each deploy,** once the rules are on the VM: the front door's network and the proxies' must reach port 443, and none of the site's others may, or nothing is deployed.
- **The local stack and CI run the same proxies** in front of their stand-ins, so a wrong path fails there first. CI holds the two compose files to the same addresses and paths.
- **A new source** is a proxy, its network and its paths. The firewall's rules stay as they are.
- **In order:** the release that brings the proxies, then the rules, by hand (`deploy/README.md`, "The egress rules"). Both come before the lottery's stopgap is first switched on (ADR 0025).
- *Considered:* rules by each source's addresses, refreshed from DNS: a source behind a CDN shares its addresses with many sites, and a change between refreshes cuts it off. And one forwarder for all outside traffic, with every network internal: the database's would pass through it too, so each restart of it would interrupt every service.

## Evidence

The quakes spike, 2026-12-18 (`spikes/quakes/README.md`):
- **USGS, 7 requests in all, spaced out** (3 by hand, 2 by the service, 2 reads of its pages for the terms): `2.5_day.geojson` answered 200 with 50 features, 36,109 bytes (5,618 gzipped), `last-modified` on the minute and `cache-control: public, max-age=60`, no ETag. The same URL with `If-Modified-Since` set to that `Last-Modified`, 23 s later, answered **304** with no body. `robots.txt` answered 404. The service's own two runs, 90 s apart, both got 200: the feed had been regenerated in between.
- **Against a local stub** (never USGS): a 5xx got 3 attempts and then stopped; a 503 then a 200 succeeded on the second; a 429 with `Retry-After: 1` waited 1 s; `Retry-After: 3600` ended the run after one attempt; a 404 and each broken body (not JSON, a latitude of 200, a missing `time`, `features` renamed) got one attempt and wrote nothing; a hanging server was cut off by the timeout on each of 3 attempts.
- **End to end with Oracle Free:** each failure (5xx, 429, a maintenance page, a latitude of 200) left the rows and `as_of` unchanged and counted a failure; a 304 moved `as_of` on and nothing else; 500 features were merged in one round trip, and a row older than 30 days was deleted; on SIGTERM, `docker stop` took 299 ms idle and 225 ms with a fetch hanging on a stub that never answered.

The egress rules, 2027-01-01, with production's own compose file, proxies and script, in a throwaway Docker with no network, and stand-ins for everything outside, never a real host:
- **Each source through its own proxy alone:** the lottery's own client got both games' answers, with its own User-Agent and nothing of the inside added. Another path, a POST, another host, a bare address and the other service's proxy were refused, and so was everything outside from every other service. All of them still reached the database and one another.
- **The name is checked:** with another server answering at the source's name, its certificate from another authority, the proxy passed nothing on.
- **The front door** got its certificate, and a visitor the page, with the rules in.
- **The rules** went in by a reload while everything ran. They held after every network was made again with other addresses, and after a start with the rules in place before Docker.
- **Each of the ten rules left out in turn, and five breaks of the compose file,** failed at least one check.

## Consequences

- A source down for a day shows day-old data with its date, never an error page.
- A changed format is caught before it reaches the tables, and raises the alarm after 3 runs.
- At 15 minutes, USGS's feed (regenerated every minute) is new at almost every run, so conditional requests will rarely save a body there. They cost nothing and are the polite default; they matter more for daily sources.
- Each service carries its own fetch code. A helper per language (ADR 0008's helper packages) holds the retry and conditional-request logic once a second service in that language fetches.

## Alternatives considered

- **A separate fetcher container** writing to the service's schema: a second process and a second credential per source, for no gain at 15-minute intervals.
- **The host's timer** (systemd) calling the service: the job's state and lock would still live in the service, with a second place to configure it.
- **A scheduling crate** (`tokio-cron-scheduler` and the like): cron expressions and more dependencies, and overlapping runs unless guarded; an interval and an awaited loop need neither.
- **Fetching on a reader's request** with a cache: a reader's request would wait on USGS, and an outage would fail pages.
