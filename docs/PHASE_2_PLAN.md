# namuroh — Phase 2: The personal site, and a service in each language

**Status:** Accepted, 2026-12-17. Proposed 2026-12-16.
**Goal:** Put the owner's personal site up first, then prove each remaining main language (TypeScript, Rust, Python) with a small service whose failure costs nothing, against the single-page app, sign-in and the platform Phase 1 built. Each new language arrives with everything a service in it needs: token checks, a contract server, a pool within its session cap, its migrations, its place in backups and the drill, and the conformance suite passing.

---

## Why this order

- **The personal pages matter most, and go up first.** The site exists first as the owner's own page: CV, resume, research and experience. So the single-page app comes first, then the pages service that holds that content.
- **Each other language is proven on something disposable.** A new language brings its own risks: a token library (#39), a contract server (#44), and how its pool holds sessions (ADR 0010). Rust's and Python's first services are small demonstrations, so a bug in a beta driver or a new library breaks a demo, not the site. Each still exercises the whole platform: database reads and writes, a scheduled fetch of outside data, signed-in writes, and its contract.
- **The data model comes before the code.** v1's lesson (Phase 0, "Why Phase 0 exists"): each service's migration and contract are written before its handlers.
- **The blog waits.** It's the least important piece, and comes after everything else.

v1 (`mk-imagine/namu`) was read for this plan, 2026-12-16 and 12-17. Its roster system is shelved, discussion-session assignment, attendance and section settings included, for a full redesign later. What Phase 2 takes from v1 comes from its other parts: the public site (canopy), the admin app (treehouse), the blog, trunk's invites and roles, and the travel proxy.

---

## What Phase 1 learned

What held:
- **The platform works end to end.** A merge reaches production with no manual step (ADR 0011). A rollback in production took 42 s (#93). The VM was destroyed and rebuilt in 1 h 31 min with nothing lost (#163). The monthly drill restores the newest backup, sign-in included (#51). Twenty alarms watch it, on one channel (ADR 0015).
- **Building fresh from the ADRs** gave each piece a test before production. Most production surprises were OCI's, not the code's.

What it taught, each now fixed and checked:
- **A value stored outside the code overrides the code without anyone seeing it.** Resource Manager's stored variables outlived their purpose twice (#162, #143). The stack now stores only what can't be in code.
- **State belongs with what it describes, not with the machine that wrote it.** The drill's last pass lived on the boot volume and was lost by a rebuild (#165).
- **A value posted by a job that also changes what it measures is read under that job's lock** (#175).
- **A tool's defaults can quietly undo a decision.** keycloak-config-cli's import cache kept a console edit alive through deploys (#171).
- **Provider quirks surface only when applied.** OCI read `{{` in an alarm's text as a variable, and the apply failed halfway (#176). `infra/package.sh --check` now catches it before upload.
- **Each production step goes through a session on the Mac,** since namurim holds no production credential (ADR 0001). That works, but costs a round trip per step. The OCI console also signs out after about 2 h 40 min.
- **CI depends on Docker Hub.** On 2026-12-16 it refused every pull for about 15 minutes (`429`, "too many failed login attempts") and failed three PRs. Nothing was wrong with the code.

---

## Decisions already made

| Decision | Decided |
|---|---|
| The main languages are Rust, Go, TypeScript and Python. Multiple services in multiple languages is a goal in itself | 2026-12-07 (Phase 0) |
| All data lives in Oracle Autonomous Database (Always Free), one schema per service | 2026-12-07 (Phase 0) |
| Services identify a user by `namuroh_uid`, check tokens against Keycloak's published keys, and read only the claims contract | ADRs 0005, 0007 |
| Every service's API is a contract, with generated types (ADR 0008). The first service with a second contract settles #42, #43 and #45 | 2026-12-11 (Phase 1) |
| Sessions are allocated on demand within the 30. Each service user's cap is set by its profile, and CI checks the total (ADR 0010) | 2026-12-11 |
| No standing staging environment | 2026-12-12 (Phase 1, #66) |
| No scheduled VM backups; the VM is rebuilt instead | 2026-12-16 (#69) |
| The public site is a single-page app, served as a service of its own. The admin pages are part of the same app; every service still checks the caller's group itself | 2026-12-16 |
| The personal pages (CV, resume, research, experience, and the like) are editable in the admin pages, not hard-coded | 2026-12-16 |
| Pages, and later blog posts, are pre-rendered when published (see Stage 2) | 2026-12-16 |
| Languages: TypeScript for the app and the pages service; Rust for quake watch, then the blog; Python for the lottery calculator, then accounts | 2026-12-16 |
| `whoami` stays, as the platform's canary: the drill's sign-in check and the conformance suite's reference service. It holds no sessions while idle | 2026-12-16 |
| The session budget for Phase 2's services is settled in Stage 0, by measurement | 2026-12-16 |
| Invites stay: by email, to students and others, and per service | 2026-12-16 |
| The lottery's data: hand-entered rules and fixed prizes with New York's open data as the base; a stopgap daily fetch from the California Lottery's site behind a switch; permission asked for (Stage 4) | 2026-12-17 |
| The lottery calculator (ADR 0025): New York's open data dropped; California's stopgap, behind its switch, the source of draws, jackpots, payouts per tier and California-only games; four slices. Python as a server: Starlette on uvicorn, its request checks and its helper package (ADRs 0008, 0007, 0002 and 0010 revised) | 2026-12-22 |
| Email through OCI Email Delivery from `notify.namuroh.com` or the owner's school account, chosen by a setting (Stage 0) | 2026-12-17 |
| Both demonstrations (quake watch, the lottery calculator) carry an explicit notice: for demonstration and entertainment purposes only, and what users save in them is not considered secure in any way. *Changed 2026-12-31:* the next two rows | 2026-12-17 |
| The lottery calculator's notice is short: for entertainment, educational and demonstration purposes only, and not financial advice, with a problem-gambling helpline. What else it said stands where it applies (ADR 0025) | 2026-12-31 |
| Quake watch carries no notice; it keeps the credit to the U.S. Geological Survey (ADR 0024) | 2026-12-31 |
| Out of Phase 2: v1's roster system (shelved for a redesign), the travel proxy (v1's, and its standalone successor `namu-shadowproxy`, are both taken down), and the blog until the end | 2026-12-16 |

---

## Stages

Each stage ends in production, with the platform's checks covering it: backups, the drill's fingerprint, the session budget and the alarms.

### Stage 0 — Decisions and spikes

- **The session budget** (decided 2026-12-16: by measurement). Over DRCP, Python's and Node's pools kept idle sessions, where Rust's and Go's handed them back. A spike measures what one Python and one Node pool hold against Oracle Free, idle and busy. Then the budget is planned for every Phase 2 service with Keycloak, the runner and the backup. If it doesn't fit: pooled sessions (ADR 0010's DRCP option) or a second database, decided before Stage 2. *Done 2026-12-17:* with an idle timeout set, Python's and Node's pools hand idle sessions back too; Python's default (0) keeps them. The services' caps add up to 12 of 22, and everything at once peaks at 25 of 30, so it fits without DRCP or a second database (#193, `spikes/pool-sessions/README.md`, ADR 0010 revised).
- **TypeScript and Rust token libraries** (#39), and whether TypeScript at a trust boundary needs a runtime validator (#48). *TypeScript's done (2026-12-17):* jose with a key cache of its own (ADR 0007), and Ajv against the contract (ADR 0008, rule 3). Rust's waits for Stage 3.
- **Contract servers in Rust and TypeScript** (#44). *TypeScript's done (2026-12-17):* `node:http`, 85 of 85 conformance checks (ADR 0008; `spikes/ts-service`). Rust's waits for Stage 3.
- **The app:** its framework, how the gateway serves it beside the API, and its browser tests. *Decided (2026-12-17, #194):* ADR 0018.
- **Pre-rendering:** where the pre-rendered files live and how the app's server returns them. *Decided (2026-12-17, #195):* ADR 0019.
- **Outbound fetches from the VM:** the first services to call the internet from production. Each fetch has a timeout, retries with backoff, and a stored snapshot shown "as of" its time, so an outage or a changed page makes the data stale, never the page broken. The rules proposed on #196 (research 2026-12-17) become an ADR with quake watch:
  - timeouts, and at most 3 attempts with backoff;
  - an honest user agent naming no person;
  - conditional requests;
  - validation against a schema, keeping the last good data;
  - alarms on stale data, not on single failures;
  - each source's terms, robots.txt and license recorded, with the date checked.
- **Email** (for Stage 5; decided 2026-12-17, #197). About 160 invites, sent together, once every 11–12 months, to students' school addresses (the school's Microsoft 365). Two ways to send, chosen by a setting, each with its credentials in Vault:
  - **OCI Email Delivery,** from `notify.namuroh.com`:
    - DKIM, SPF and a custom return path on that subdomain;
    - the root's no-mail records unchanged, which revises ADR 0014;
    - free to 3,000 a month, then billed, so the sender caps itself well below that.
  - **The owner's school account** over SMTP (Exchange Online). Mail from inside the school's own tenant is the likeliest to reach students' inboxes. To check in the spike:
    - whether Exchange Online still allows password sign-in for SMTP, or needs OAuth2 (XOAUTH2), which takes the school IT's consent;
    - the account's sending limits.
  - **Either way,** the sender:
    - queues the batch and paces it under each provider's rate limit;
    - records each invite's send, so a failed run resumes without sending anyone a second copy.
  - **Keycloak's own mail** (password resets) uses the same provider's SMTP settings.
  - **A spike first:** one test through each way to a Gmail, an Outlook and a school address, checking inbox placement and that SPF, DKIM and DMARC pass.
- **Access per service** (for Stage 5): Keycloak groups and token audiences (#27).
- **CI's images off Docker Hub,** or through a mirror, if pulls keep failing.

### Stage 1 — The single-page app (TypeScript)

The public shell at `namuroh.com`, sign-in through Keycloak (email and password, and LinkedIn through Keycloak's identity provider, which replaces v1's own LinkedIn code), and the admin area, shown to the admin group. It calls the services' contracts through the gateway, with types generated from them (ADR 0008). v1's front-end gaps don't carry over: the gateway's session refreshes itself, and there are no cookies across origins.

### Stage 2 — Pages (TypeScript, its first service)

The owner's CV, resume, research and experience, as Markdown in the pages service's own schema, edited in the admin area.
- **A thin slice first:** one read-only page end to end, then editing, then pre-rendering. The slice is TypeScript's proof of concept: its token checks, contract server, pool, budget line, CI, backups and drill. *Slice 1 built 2026-12-17:* the pages service serves a published page to anyone at `/api/pages/published/{slug}`, through the gateway's public reads, and the admin group's list at `/api/pages/all`; the app renders it at `/{slug}`. Its first page is a draft in production until pages are pre-rendered (#199, ADR 0020). *Slice 2 built 2026-12-18:* the admin area edits pages: the list at `/admin/pages`, a new page at `/admin/pages/new`, the editor at `/admin/pages/edit/{slug}`, with a live preview drawn by the public page's components, publish, unpublish, and delete after a confirmation. Every write is conditional on the page's version (`If-Match`, or `If-None-Match: *` to create), so a change made in another tab is never overwritten unseen; the runtime user writes `pages` alone. Nothing is published in production until slice 3 pre-renders pages (#199, ADR 0020's revision of 2026-12-18).
- **Pre-rendered when published.** Publishing a page renders it to a complete HTML file: its content, its own title and description, and link-preview (Open Graph) tags. The app's server returns that file for the page's address, then the app takes over. The renderer is TypeScript and shares the app's Markdown components, so the two can't drift. The database stays the source of truth: the files are a cache, rebuilt on publish and at each deploy. Without it, link previews (LinkedIn, Slack, email) show only the site's generic title, search engines see an empty shell, and a missing page returns 200.
- **How a visit is served** (decided 2026-12-17). The single-page app shows everything; each service gives it data through the gateway; only the pages service's content is pre-rendered.

  | Visit | Shown first | Then |
  |---|---|---|
  | A direct visit to a page, such as `/cv` | the pre-rendered page, from the app's server | the app loads in the background and takes over |
  | A direct visit to a demonstration, such as `/quakes` | its pre-rendered shell: title, description and a loading indicator, in HTML and CSS | the app loads, fetches from that service and renders; if the service is down or slow, it says so, with the data's "as of" time |
  | Any move once the app is running | nothing new from the server | the app fetches from the right service (pages, quake watch, the lottery) and renders in the browser |
  | A link-preview bot or a search engine | the pre-rendered page or shell | its own title and description |

- **Demonstrations embedded in pages:** a page's Markdown can hold a placeholder for a demonstration. The pages service stores only the placeholder, and its pre-rendered file has an empty slot with a loading indicator. In the browser, the app puts the demonstration's component there, which calls that service directly. The pages service never calls the demonstrations: they stay services of their own, with their own schemas, and a failing demonstration can't take a page down.

### Stage 3 — Quake watch (Rust, its first service)

A demonstration of USGS's public earthquake feed (public domain, no key, GeoJSON, updated every minute).
- **The fetch:** a scheduled job in the service, every 15 minutes, upserts the past day's quakes by USGS event ID, and deletes rows older than 30 days.
- **Public reads:** recent quakes, filtered by magnitude and region.
- **Signed-in writes:** a user saves a place and a radius, keyed by `namuroh_uid`, and sees the quakes near it.
- **It exercises** Rust's beta Oracle driver (reads, batch upserts and deletes), outbound HTTPS, a scheduled job, token checks, a contract with lists, optional fields and coordinates, and its session cap under the job and requests at once.
- **No notice** (changed 2026-12-31, ADR 0024). That saved places are not considered secure in any way is said beside them, once they come.
- **Shown** on a screen of its own (`/quakes`), with a pre-rendered shell, and embeddable in pages.

### Stage 4 — The lottery calculator (Python, its first service)

A demonstration of why playing the lottery is a net loss: each game's expected return "today".
- **Data** (decided 2026-12-17, after #196's research). The California Lottery publishes no feed, and its terms of service forbid automated use of its site for any purpose (§12, §16). California pays Powerball's and Mega Millions' tiers 2–9 from the pool, so its payouts exist only on its site. Three sources:
  1. **Permission:** the owner asks the California Lottery, and LotteryUSA, for permission or a feed (the correct fix).
  2. **The base, always on:** Powerball and Mega Millions, with:
     - their rules, odds and national fixed prizes, entered by hand from the official rules with the date read;
     - winning numbers from New York's open data, once its license is confirmed. *Dropped (2026-12-22, ADR 0025):* its terms' clause against automated access was left unconfirmed, with no request sent.

     The prize table says California pays tiers 2–9 differently.
  3. **A stopgap fetch** from the California Lottery's site:
     - **what:** jackpots, payouts per tier, and California-only games, from the JSON its own pages load (`/api/DrawGameApi/...`, which robots.txt doesn't exclude), not by parsing its pages;
     - **how often:** once a day, with an honest user agent;
     - **when it stops:** at the first refusal, block or failed validation, keeping the last good data and raising an alarm;
     - **switching it off:** a setting, off on the day permission is refused or a feed is granted. The page then falls back to the base.

     *Decided 2026-12-22 (ADR 0025):* with New York dropped, the stopgap is the source of draws too, behind its switch, off by default, and recorded as against the site's terms. Its JSON's shape hasn't been read: its slice starts with a spike that reads it, one request per endpoint, and ADR 0021's egress allow list comes before the switch is first on. Signed-in tickets are checked against California's draws and payouts. No request is planned to the Powerball or Mega Millions groups, or to New York.
- **Slices** (ADR 0025):
  1. the service with hand-entered rules and the math, as public reads;
  2. the `/lottery` screen (ADR 0026);
  3. California's stopgap behind its switch, with its alarms, starting with the spike of its JSON;
  4. signed-in tickets checked against California's draws.
- **Stored** with the time each value was fetched and its source.
- **The math:** expected value per tier, a shared jackpot when several tickets win, with the tickets in a draw estimated from the jackpot (ADR 0025, 2026-12-29), lump sum against annuity, and taxes.
- **Signed-in writes:** a user saves games and tickets: the game, the draw date, the numbers, the price paid. After each draw, a job matches every saved ticket to its prize tier, and the user sees what they spent against what they won, beside the expected value for the same tickets.
- **It exercises** relational data (games, draws, tiers, tickets), constraints and joins, validation against each game's rules in the contract and the database, a job writing derived results for many users, and real computation.
- **Tickets are visible only to their owner,** never public and not in the admin area, and the owner can delete them.
- **The notice** (shortened 2026-12-31, ADR 0025): for entertainment, educational and demonstration purposes only, and not financial advice, with a problem-gambling helpline. What else applies is said where it does: that the site isn't affiliated with any lottery, whose official rules and results control, with the numbers' assumptions; that ticket numbers and saved choices are not considered secure in any way, beside the tickets. The page presents the math of a net loss, not a ticket tracker.
- **Shown** on a screen of its own (`/lottery`), with a pre-rendered shell, and embeddable in pages.

### Stage 5 — Accounts (Python)

Invites and access, through Keycloak's admin API.
- **Invites by email:** to students and others, each granting access to one or more services (Keycloak groups). An invite can be tied to an email address, listed and revoked, and shown as a QR code. Keycloak has no built-in "link that grants a group", so this service holds the invites.
- **Sending** a batch (about 160 at once, yearly) through either email provider (Stage 0), paced, resumable, each invite sent once.
- **Users and their groups,** listed and assigned in the admin area.
- v1's invite flaws don't carry over: the raw token stored beside its hash, a check against every invite ever made, no listing or revoking, and no page that redeemed the link.

### Later — The blog (Rust)

Posts with drafts and a publish date, pre-rendered like pages. v1's blog gaps are fixed from the start: no paging, a 32 KB cap on bodies, a duplicate address returning 502, and address edits silently dropped.

---

## Carried from Phase 1

These stay in the `Later` milestone unless a stage needs them:
- **Operations:** the in-place restore runbook (#184), and in-place restores inside the drill (#182). Also overlapping deploys (#65), a copy of backups outside `namuroh` (#58), and images pinned outside Dockerfiles (#189). Data-volume backups stay a possible future feature (#180).
- **Keycloak:** many users (#23), its manual migration strategy (#22), audiences through groups (#27, needed by Stage 5), and a profile lookup if a service needs names or emails (#28).
- **Checks:** proxy authentication for schema owners (#18), locking `db_backup` (#53), old addresses after a restore (#55), and console tools' sessions (#63). Also the gateway's unexplained mutation-test failure (#113).
- **`namuroh-dev`:** re-creating its `KEEPALIVE` with the next admin-folder run there (#102), and the Rust Oracle driver's first update PR (#72, with Stage 3).

---

## Phase 2 exit criteria (draft)

- The owner's pages are live at `namuroh.com`, edited in the admin area, and pre-rendered: a shared link previews with the page's own title.
- One service each in TypeScript, Rust and Python runs in production beside `whoami`, each with:
  - its own schema, in the nightly backup and the drill's fingerprint;
  - its contract served and generated;
  - its tokens checked by the conformance suite;
  - its cap in the session budget.
- Quake watch and the lottery calculator fetch their data on schedule and survive the source being down; the lottery calculator shows its notice.
- An invite sent by email grants access to a chosen service.
- Signing in, each service and the admin area are tested end to end in a browser in CI.
- The drill still passes, and spending stays at $0.
- A Phase 3 plan, drafted from what Phase 2 learned.

---

## Out of scope

- **v1's roster system,** including discussion-session assignment, attendance and section settings: shelved, for a full redesign later.
- **The travel proxy:** v1's, and its standalone successor `namu-shadowproxy`, are both taken down. If it comes back, it would be a Go service (sing-box is Go).
- **A kill switch per service,** and a service-health page: alarms cover health; a kill switch would be the gateway's, if ever needed.
