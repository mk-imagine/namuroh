# namuroh — Phase 0: Spikes

**Status:** Complete, 2026-12-11. Phase 1 continues in `PHASE_1_SKELETON.md`.
**Goal:** Prove the risky assumptions with small, throwaway experiments before writing any product code. Each spike ends in a written decision (ADR). Spike code is not carried into Phase 1.

---

## Why Phase 0 exists

namuroh is v2 of the platform. v1 (the `namu` repo, kept as a read-only reference) needed repeated cross-service refactors. The main causes were:

- an ORDS/PL-SQL layer that spread every field change across four layers (table, PL/SQL handler, Go struct, TypeScript type);
- a data model settled after features were built;
- identity split between two services (trunk and leaf-roster);
- tests that checked pieces in isolation, never whole user workflows.

v2 targets each of these. Phase 0 checks that the replacement pieces actually work before anything is built on them.

---

## Decisions already made

| Decision | Decided |
|---|---|
| Multiple services in multiple languages is a goal in itself | 2026-12-07 |
| Main languages: Rust, Go, TypeScript, Python. Possibly later: R, Haskell, Julia, C++, MATLAB | 2026-12-07 |
| All data lives on Oracle Autonomous Database (Always Free), one schema per service | 2026-12-07 |
| Single sign-on through an existing OpenID Connect provider; maybe build our own later | 2026-12-07 |
| The sign-in provider is Keycloak, storing its data in its own Oracle schema | 2026-12-07 |
| Prefer lightweight tools and libraries; avoid heavy frameworks and runtimes. Keycloak is a deliberate exception (see below) | 2026-12-07 |
| Repo is `namuroh` (private on GitHub); the v1 `namu` repo stays as a reference | 2026-12-07 |
| OCI home region is San Jose (confirmed 2026-12-10; it is the tenancy's only subscribed region) | 2026-12-07 |
| namuroh runs in its own OCI tenancy, `namuroh`, apart from namurim's `qweezy` | 2026-12-10 |
| The `namuroh` tenancy holds production only. Development databases, Phase 0's included, go in the `qweezy` tenancy beside namurim (compartment `namuroh-dev`). Production data never leaves `namuroh` (see ADR 0001) | 2026-12-10 |
| A $1 monthly budget on the whole tenancy (`namuroh-any-spend`) emails the tenancy's sign-in address on any actual spend (1%, about a cent) and on a forecast of $1. Created in the console; Phase 1's Terraform takes it over | 2026-12-10 |
| VMs get backups eventually: rotating volume backups within Always Free's 5, always leaving at least 1 slot free (Phase 1; see open question 6). *Superseded 2026-12-16 (#69):* no scheduled VM backups; the VM is rebuilt instead (#163) | 2026-12-10 |
| Every Always Free database gets a daily keep-alive query, as a user that can only sign in, plus Oracle's stop and deletion warnings by email. Always Free stops a database after 7 days without activity, and may delete one that stays stopped for 90 days. `namuroh-dev`'s runs on namurim (namurim decision 59). Production's runs on production's own server (Phase 1) | 2026-12-10 |
| All development in Docker; nothing installed on the host | Standing rule |
| The gateway handles browser sign-in; services only check tokens against the provider's published keys (ADRs 0006, 0007) | 2026-12-11 (proposed 2026-12-07) |
| Services identify a user by `namuroh_uid`, a custom token claim. They read only the claims in S3's claims contract, never `sub` or provider-specific claims such as `realm_access` | 2026-12-10 (proposed 2026-12-07) |
| `namuroh_uid` is Keycloak's user ID, a random UUID that Keycloak's built-in User Property mapper puts into the claim. Every user has one in their first token, however they arrived (password, an outside provider such as LinkedIn, an admin, an import). Exports and imports keep it (checked 2026-12-10). Our own sign-in provider, if we build one, adopts these IDs as its user keys and issues new ones in Oracle with `UUID()`. A separate registry of IDs is needed only for a third-party provider that can't keep them, and would be seeded with the existing IDs. Wherever `namuroh_uid` is stored as a user's identity, it is a primary key or unique column, so the database refuses a duplicate rather than letting two users share an ID. Keycloak's `USER_ENTITY.ID` already is one. A collision fails just that sign-up, cleanly, and trying again draws a new ID. Keycloak gets no retry plugin (S2's uid-retry add-on, not adopted). Our own provider, if built, draws again on a duplicate key in its own code | 2026-12-10 |
| Each service takes the token issuer and its key URL as configuration, so changing sign-in providers changes settings, not code | 2026-12-10 |
| Each service gets its own token: the gateway exchanges the user's token for one whose audience is that service alone (standard token exchange, RFC 8693), so no service can replay a user's token at another. S3 measured about 10 ms per exchange, once per service per access-token lifetime, cached per session | 2026-12-10 |

## Assumptions to confirm

- The gateway (trunk) stays in Rust.
- Redis stays, for gateway sessions and service heartbeats.
- One compute VM runs all services; the database runs separately on Autonomous Database.

---

## Facts checked on 2026-12-07

**Autonomous Database, Always Free:**
- At most 2 databases per tenancy, 30 concurrent sessions and 20 GB each.
- **No restore.** Oracle takes backups, but an Always Free database cannot be restored from them; restore requires upgrading to a paid instance. All data needs backups we run ourselves (see S5).
- **Pay-as-you-go accounts get the same Always Free limits.** The account type only makes upgrading possible. The smallest paid database is 2 ECPUs; at Oracle's list price of $0.336 per ECPU-hour (from an FAQ that may be dated), that is about $490 a month if it runs all the time, plus storage. It is not known whether backups taken while a database was Always Free can be restored after upgrading.
- A database stops after 7 days without activity and is deleted if it stays stopped for 3 consecutive months.
- Oracle's current release is 26ai, the continuation of the 23ai line (Instant Client and the Free images are numbered 23.26.x).
- Oracle's provisioning page says Always Free 26ai is offered in every commercial region except Bogota, Riyadh and Singapore West, which includes San Jose. An older APEX page lists fewer regions, so confirm in the console (S0).

**Compute:**
- Oracle's Always Free docs now give "all tenancies" 1,500 OCPU-hours and 9,000 GB-hours of Ampere A1 a month, which is 2 OCPUs and 12 GB (half the old 4 / 24). Oracle never announced the cut.
- Oracle's price list says something different for paid tenancies: it still bills A1 at $0 up to 3,000 OCPU-hours and 18,000 GB-hours a month (parts B93297 and B93298), enough for 4 OCPUs and 24 GB around the clock.
- The account is pay-as-you-go, so running a 4 OCPU / 24 GB VM and watching the billing settles which applies. If Oracle charges for the amount above 2 / 12, it costs about $28 a month; scale back to 2 / 12. v1's bill has since answered this for April to December 2026 (see the next section).

**Drivers and local database:**
- Oracle Database Free container images have native arm64 builds (`gvenzl/oracle-free`, and Oracle's own `container-registry.oracle.com/database/free`).
- Oracle now maintains a pure-Rust driver, `oracledb`, which needs no Instant Client. It is in beta (26.0.0-beta.1). A community alternative is `oracle-rs`. Check the publisher before adding `oracledb`: an unrelated older crate used the same name.
- go-ora, python-oracledb (thin mode) and node-oracledb (thin mode) need no Instant Client.

**Sign-in providers:**
- **Keycloak** (chosen) supports Oracle (19c and 23ai/26ai) and runs on the JVM. Its sizing guide plans about 1,250 MB of memory per instance (about 1,000 MB idle), roughly 10% of a 12 GB VM. The Oracle JDBC driver is not bundled, so it needs a small custom image.
- **Rauthy** (fallback): Rust, about 35–65 MB of memory for small setups, embedded storage by default, admin UI, passkeys, encrypted backups to S3-compatible storage. It cannot use Oracle.
- **Pocket ID** (Go): passkey-only sign-in, single binary, SQLite by default.

---

## Facts checked on 2026-12-10

From the `namuroh` tenancy's console: Resource Explorer, the Always Free create dialog, and Cost Analysis for Mar 1 to Dec 10, 2026.

**The tenancy before S0:**
- Created 2026-03-22. San Jose is its only subscribed region, and root was its only compartment.
- Nothing was active: only the IAM defaults from sign-up, plus v1's custom image `namu-forge-baseline-2026-03-31`, already deleted. There was no budget.
- The Always Free create dialog in San Jose offers 26ai (the default) and 19c. The form otherwise defaults to a paid database (2 ECPUs, 1 TB), so check the Always Free switch.

**v1's bill, from sign-up to the Dec 7 teardown:**
- **$45.57 in all.** $45.40 was one 150 GB block volume at Balanced performance (10 performance units per GB): $27.24 for storage at $0.0255 per GB-month, and $18.16 for performance units at $0.0017 per unit per GB-month. It existed from the end of April until the teardown, about $6.20–6.40 a month. The other $0.17 was custom image storage.
- **Boot volumes were free.** The two VMs' boot volumes, about 94 GB together, were billed under "Block Volume - Free" at $0. That includes the boot volume of the VM that was stopped for most or all of the period.
- **The block volume was billed in full,** although 94 + 150 = 244 GB is only 44 GB over the 200 GB of boot and block storage that Oracle's Always Free page describes. See open question 5.
- **Images and backups were not the cost.** The custom image (about 11 GB) is billed on its own line, Compute / Custom Image Storage, not as block storage. No volume backups appear in the usage at all.
- **A1 at 4 OCPU / 24 GB was billed $0.** One VM ran 4 OCPUs and 24 GB around the clock from April to the teardown (2,976 OCPU-hours and 17,856 GB-hours in each 31-day month), and A1 cost $0.00 every month. The tenancy is pay-as-you-go: it was billed for storage. This supports the price-list reading above over the Always Free page's 2 / 12.

**Where Phase 0's database lives:**
- S0 first created `namuroh-p0` in a `phase0` compartment of the `namuroh` tenancy. The same day, development moved to `qweezy`: `namuroh-dev` (26ai, 23.26.4.1.0, Transaction Processing) in its compartment `namuroh-dev`. `namuroh-p0` and `phase0` were then deleted, leaving `namuroh` with only the IAM defaults and its budget.
- `qweezy` is also in San Jose. Before this, it held only namurim and its budget, with no databases.
- Both tenancies' allow lists hold the Mac and namurim for Phase 0. In Phase 1, production's list drops namurim.

---

## Proposed stack for Phase 0

| Concern | Choice | Weight note |
|---|---|---|
| Local database | Oracle Database Free 26ai container | Dev and tests only |
| Cloud database | Autonomous Database, Always Free | Uses no compute on the VM |
| Go database access | go-ora | Pure Go |
| Rust database access | Oracle's `oracledb` crate (beta); fallback `oracle-rs` | No C client library |
| Python database access | python-oracledb, thin mode | Already proven against Autonomous Database in v1 |
| Migrations | The v1 `tools/migration-runner` (python-oracledb thin), generalized to one folder per schema | No Java tools (no Flyway, no Liquibase) |
| Backups | Data Pump export run from SQL, copied to OCI Object Storage, for every schema including Keycloak's | One mechanism for all data: a nightly job in the database, encrypted, with no stored secret (S5, ADR 0009) |
| Sign-in provider | Keycloak on Oracle; fallback Rauthy | A 1400 MiB limit, about 920 MiB at worst with its heap capped (S2, ADR 0004); the one deliberate heavy component |
| Gateway | Rust/Axum with one OpenID Connect client library | The only place that runs the full sign-in flow |
| Token check in services | A small JWT library per language | |
| Contracts | OpenAPI / JSON Schema files; generate types only, at build time | Adds nothing at runtime beyond a JSON library (S4, ADR 0008) |
| End-to-end tests | Hurl for HTTP flows; Playwright only where a real browser is needed | Test time only |

---

## Decision: sign-in data lives on Oracle, with Keycloak

Keycloak is the one deliberate exception to the lightweight rule. Its weight buys three concrete things:

- **One backup system.** Always Free cannot restore, so every piece of data needs our own backups. With Keycloak, its schema is backed up the same way as every other service's.
- **An easier path to our own sign-in provider.** If we build one, its data will live in Oracle too. Moving users, their IDs and their password hashes becomes a SQL job inside one database.
- **Everything survives a VM teardown.** The VM holds no data that is not also in Oracle.

**The cost:** a 1400 MiB memory limit (about 920 MiB at worst, with its heap capped; S2), a Java runtime, a custom image to add the Oracle JDBC driver, at most 5 of the database's 30 sessions, and a larger admin model to learn.

**Keeping a later switch cheap.** Whether we move to our own provider or back to a lighter one, no service should have to change. That holds if:
1. services read only the claims in the claims contract, `namuroh_uid` above all, never `sub` or Keycloak-specific claims (decided above). A new provider then has to reproduce just that list, and keep each user's `namuroh_uid`;
2. services take the issuer and its key URL as configuration (decided above);
3. realms, clients and groups are defined as code (a realm file imported at startup), so they can be recreated in any provider;
4. user exports include IDs and password hashes. S2 found Argon2id with standard parameters, which another provider, or our own, can verify as they are;
5. we accept that users re-register passkeys, since most providers cannot import them. Our own provider might keep them, since a passkey belongs to the sign-in domain rather than the software, if it keeps the domain and imports the public keys (not verified).

---

## Spikes

S0 and S4 can start any time. S1, S2 and S3 run in that order; S5 follows S0 and S1. Each spike runs locally first, then against the cloud database where relevant.

### S0 — Cloud database setup

**Question:** Does the San Jose home region offer Always Free 26ai, and how will services connect?

**Steps:**
1. Confirm the home region, and which versions the Always Free create dialog offers there.
2. Create one database.
3. Choose TLS without a wallet (with an access control list) or mutual TLS with a wallet.

**Pass:** an Always Free 26ai database exists, and a Python script in Docker connects to it over TLS.

**If 26ai is not offered:** options include 19c in the cloud with 26ai locally (plus a test job against a cloud dev database to catch version differences). Bring this up for a decision; do not choose silently.

**Note:** Phase 0 data is disposable, and its database is `namuroh-dev` in the `qweezy` tenancy. Always Free stops a database after 7 days without activity, so a daily query from namurim keeps it running, and Oracle emails a warning before any stop. If it stops anyway, start it in the `qweezy` console.

**Output:** ADR on the database version and connection mode.

### S1 — One schema per service, direct SQL

**Question:** Can Go and Rust services each use their own schema directly, with the database enforcing isolation?

**Steps:**
1. Run the Oracle Free container in compose. Create schema users `svc_go` and `svc_rust`.
2. Apply a migration to each schema with the migration runner.
3. A Go service (go-ora) and a Rust service (`oracledb` crate) each insert a row and read it back, running in Docker on arm64.
4. Confirm `svc_go` cannot read `svc_rust`'s tables, and the reverse.
5. Repeat steps 2–4 against the cloud database.

**Pass:** every step works on both targets. Record image size and idle memory for each service.

**If the Rust beta driver fails:** try `oracle-rs`. If that also fails, record why and decide between Instant Client (heavier) or keeping Rust services away from the database.

**Output:** ADRs on database access per language, and on the migration tool and folder layout.

### S2 — Keycloak on Oracle

**Question:** Does Keycloak run on Oracle within its memory and session budget, and can we get our data out of it?

**Steps:**
1. Build a custom Keycloak image for arm64 that adds the Oracle JDBC driver.
2. Run it against the local Oracle container in its own schema, `svc_keycloak`, with its connection pool capped at about 5 and a hard container memory limit of about 1.4 GB.
3. Define the realm, clients, groups and a test user in a realm file imported at startup, so any environment can be rebuilt from scratch.
4. Create groups that mean "may use service X".
5. Give the test user a `namuroh_uid` attribute and map it into tokens as a custom claim.
6. Restart Keycloak and confirm nothing is lost.
7. Export the realm and record what comes out: user IDs, emails, groups, and whether password hashes are included and in what format.
8. Repeat steps 2–6 against the cloud database.

**Pass:**
- Tokens carry the group claim and the `namuroh_uid` claim.
- Keycloak stays inside the memory limit at idle and through a sign-in burst; actual memory and startup time are recorded.
- It never holds more database sessions than its cap.
- The export result is recorded, so the cost of a future provider switch is known.

**If it fails:** fall back to Rauthy, with its data on the VM and encrypted backups to OCI Object Storage, and record why.

**Output:** ADR on the sign-in provider, its configuration-as-code layout, and its exit path.

### S3 — Single sign-on through the gateway

**Question:** Can a user sign in once and move between services, with each service checking tokens itself?

**Steps:**
1. The Rust gateway signs users in with Keycloak (authorization code flow with PKCE). It keeps the session in Redis, gives the browser an httpOnly cookie, and forwards an access token to services.
2. Two hello services, one in Go and one in Python, check each token's signature, issuer, audience, expiry and group claim against Keycloak's published keys. They identify the user by `namuroh_uid`, which the realm now fills from Keycloak's user ID instead of S2's hand-set attribute. Both take the issuer and key URL as configuration.
3. Add a third service the test user is not allowed to use.
4. Decide how the gateway gets a token each service accepts: one token for all services, or one per service.
5. Add a stand-in for an outside sign-in provider such as LinkedIn: a second Keycloak realm that the `namuroh` realm uses as an OpenID Connect identity provider. A user who exists only in the stand-in signs in to namuroh through it for the first time. Tests can't sign in to LinkedIn itself, and personal sign-ins stay off namurim, so this is how automated tests cover outside providers.

**Pass:** an automated test shows that:
- the user signs in once, opens service A, then opens service B without signing in again;
- service C refuses the user;
- calling a service directly without the gateway, or with a forged or expired token, fails;
- after signing out, A and B both require sign-in again;
- after Keycloak's signing key is rotated, services keep working without a restart;
- a user's first sign-in through the stand-in provider yields a token that already carries a `namuroh_uid`, which A and B accept, and signing in again yields the same `namuroh_uid`;
- a service refuses a token that has no `namuroh_uid`.

**Output:** ADRs on token contents (the claims contract: exactly which claims services may read, and where `namuroh_uid` comes from), gateway responsibilities, and the per-service auth checklist.

### S4 — Contracts and generated types

**Question:** Can one contract file keep Rust, Go, TypeScript and Python in sync without heavy tooling?

**Steps:**
1. Write a small OpenAPI spec, plus JSON Schema for shared shapes, including the leaf manifest and heartbeat.
2. Generate types only, for each language, at build time inside Docker.
3. A Go service exchanges a request with Rust, TypeScript and Python callers, all using the generated types.
4. Make a breaking change to the spec and confirm each language's build or tests fail.
5. Add a check that fails when generated code is out of date.

**Pass:** steps 3–5 work, and no generator adds a runtime dependency beyond a JSON library.

**Output:** ADR on the contract format and the generator for each language.

### S5 — Backups and restore for all data

**Question:** Always Free has no restore, so can we back up every schema ourselves, Keycloak's included, and restore it?

**Steps:**
1. Export one service schema and the Keycloak schema with Data Pump, run from SQL, and copy the files to OCI Object Storage.
2. Restore them into `qweezy`'s second Always Free database or the local container. Compare row counts, and confirm the test user can still sign in through the restored Keycloak. Phase 0's data is disposable, so `qweezy` is fine here. Production's restore drills stay inside `namuroh`: its second Always Free slot, created for the drill and deleted afterward. (S5: a local Oracle Free can't import Always Free's dumps, since its time zone file is older; ADR 0009.)
3. Decide how backups are scheduled (cron on the VM, or a scheduled job in the database).
4. Check whether Data Pump can encrypt its files on Always Free. Encrypted files could keep a copy of production's backups outside `namuroh`, as long as the key stays out of `qweezy` and off namurim.

**Pass:** the restore produces identical data and a working sign-in. Record the time taken and the file sizes.

**If Data Pump is not usable on Always Free:** fall back to a scripted export with python-oracledb, and record its limits.

**Output:** ADR on backups and restore drills.

### Connection budget (from S1 and S2 measurements)

The cloud database allows 30 concurrent sessions. Keycloak takes at most 5 (S2, ADR 0004). Reserve a few for admin tools, migrations and backups, then divide the rest among services (for example, at most 2 connections per service).

**Result (ADR 0010):** Keycloak holds 5 sessions, and 1 stays free for ADMIN and 2 for Oracle's own jobs. Services share the other 22 on demand, each capped by its pool and a database profile. The backup and migrations borrow sessions when enough are free, and wait otherwise. DRCP, Oracle's server-side pool, was tried and rejected (`spikes/drcp`).

**Output:** ADR on per-service connection pool limits.

---

## Phase 0 exit criteria

- Every spike passed, or its fallback was decided and recorded.
- ADRs written for the following. Done: ADRs 0001–0010, accepted 2026-12-11.
  - database version and connection mode;
  - database access per language;
  - migrations;
  - sign-in provider, its configuration and its exit path;
  - token claims and gateway responsibilities;
  - contracts and code generation;
  - backups and restore drills;
  - connection budget.
- Spike code archived, not reused in v2. Done: each spike's code is under a tag (`archive/spike-s0` to `-s5`, `archive/spike-drcp`); `main` keeps the READMEs.
- Phase 1 plan drafted from the ADRs. Done: `PHASE_1_SKELETON.md`, accepted 2026-12-11.

## Out of scope

- Product features, the public site and the admin UI.
- Deployment to the VM, and CI (Phase 1).
- Languages beyond the four main ones; each gets its own spike when first needed.
- Building our own sign-in provider.

## Open questions

1. **Answered 2026-12-10:** San Jose offers Always Free 26ai, and 19c (S0).
2. Whether the pay-as-you-go account gets 4 OCPU / 24 GB free (the billing test). **Answered for April to December 2026:** v1 ran a 4 / 24 VM in the `namuroh` tenancy at $0 (see Facts checked on 2026-12-10). Oracle cut its documented allowance without announcing it, so the budget alert keeps watching. A December 2026 comparison found no other provider with a permanently free VM larger than Oracle's.
3. Staging, for Phase 1 with deployment and CI. If agents on namurim are to check the deployed site in a browser, it needs a public HTTPS address (their browser refuses private addresses, the VCN and WireGuard included) and a test account made for staging (personal sign-ins stay off namurim). CI deploys it, not an agent, so production credentials never reach namurim, which runs in its own tenancy for that reason (namurim decision 3). Browser tests during development don't need staging: Hurl and Playwright run in containers next to the app. **Answered 2026-12-12 (#66):** no standing staging in Phase 1; the Phase 1 plan gives the reasons, what covers its job, and when to revisit.
4. Where CI runs, for Phase 1. Not on the production VM: CI runs every pushed branch, including the agents' unreviewed ones, so a runner there would let namurim's agents run code beside production's credentials, and a heavy run would compete with production for memory. The working plan: tests and image builds on GitHub's hosted runners (check arm64 availability for private repos, or cross-build); images released after a merge to `main`, to GitHub's container registry, by digest with build attestations; and pull-based deployment, where a small service on the VM verifies and pulls each new release, holding only a read-only registry token. If hosted runners become too slow, a separate small CI VM, apart from both namurim and production.
5. Block storage, before Phase 1 sizes the VM's disks. v1's 150 GB block volume was billed in full, although the boot volumes used only about 94 GB of the 200 GB that Oracle's Always Free page describes (see Facts checked on 2026-12-10). Find out why. Until then, assume only boot volumes are free, and add no block volumes. **Answered 2026-12-12 (#68):** Oracle treats each volume as Always Free or paid as a whole. Its Always Free page says "When you have available Always Free capacity, Block Volume automatically tries to transition an existing paid resource to an Always Free resource". The boot volumes came first, leaving about 106 GB; the 150 GB volume didn't fit, so all of it was billed: 150 GB × $0.0255 plus 1,500 performance units × $0.0017 is $6.38 a month, against the $6.20–6.40 billed (only the 44 GB excess would have been about $1.87). San Jose is the home region, so the page's other cause, a volume outside it, doesn't apply. The Phase 1 plan sizes the VM's disks by this.
6. VM backups, for Phase 1. Decided: rotating volume backups within Always Free's 5 (Oracle's Always Free page gives 5 volume backups in total), always leaving at least 1 slot free. To settle: whether a backup policy's retention can do the rotation by itself, or a scheduled job must delete the oldest backup first; which volumes to back up, including the boot volume of any stopped VM; whether custom images count against the 5 (v1's bill shows them on a separate line); and a restore drill. VM backups bring a machine back quickly. They don't replace S5: all data still lives in Oracle and is backed up there. The limit is per tenancy, so namurim's backups in `qweezy` don't count against it.

---

## Sources

- [Always Free Autonomous AI Database (Oracle docs)](https://docs.oracle.com/iaas/autonomous-database-shared/doc/autonomous-always-free.html)
- [Always Free resources (Oracle docs)](https://docs.oracle.com/en-us/iaas/Content/GSG/Concepts/alwaysfree.htm)
- [Provision an Autonomous AI Database instance (Oracle docs)](https://docs.oracle.com/en/cloud/paas/autonomous-database/serverless/adbsb/autonomous-provision.html)
- [Always Free APEX Service (Oracle docs)](https://docs.oracle.com/en/cloud/paas/apex/gsadd/always-free-apex-service.html)
- [Always Free Autonomous Database, older free tier page (Oracle docs)](https://docs.cloud.oracle.com/iaas/Content/Database/Concepts/adbfreeoverview.htm)
- [Update Always Free instance to paid (Oracle docs)](https://docs.oracle.com/en-us/iaas/autonomous-database-serverless/doc/autonomous-update-paid.html)
- [Autonomous Database ECPU FAQ (Oracle)](https://oracle.com/a/ocom/docs/autonomous-database-ecpu-faq.pdf)
- [Oracle cloud free tier limits (InfoQ, 2026)](https://infoq.com/news/2026/07/oracle-cloud-free-tier-limits/)
- [Always Free resources: compute (Oracle docs)](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
- [Oracle price list, part B93297 (A1 OCPU)](https://apexapps.oracle.com/pls/apex/cetools/api/v1/products/?partNumber=B93297)
- [Oracle price list, part B93298 (A1 memory)](https://apexapps.oracle.com/pls/apex/cetools/api/v1/products/?partNumber=B93298)
- [Oracle Database 23ai Free container images for Arm-based Macs (Oracle blog)](https://blogs.oracle.com/database/post/announcing-oracle-database-23ai-free-container-images-for-armbased-apple-macbook-computers)
- [gvenzl/oracle-free (Docker Hub)](https://hub.docker.com/r/gvenzl/oracle-free)
- [Oracle Instant Client for Linux Arm (aarch64)](https://www.oracle.com/database/technologies/instant-client/linux-arm-aarch64-downloads.html)
- [oracledb crate (docs.rs)](https://docs.rs/crate/oracledb/latest)
- [oracle-rs crate (docs.rs)](https://docs.rs/crate/oracle-rs/latest)
- [Keycloak supported configurations](https://www.keycloak.org/server/supported-configurations)
- [Red Hat build of Keycloak: supported configurations](https://access.redhat.com/articles/7033107)
- [Keycloak: concepts for sizing CPU and memory resources](https://www.keycloak.org/high-availability/concepts-memory-and-cpu-sizing)
- [Rauthy (GitHub)](https://github.com/sebadob/rauthy)
- [Pocket ID (Railway template)](https://railway.com/deploy/pocketid)
- [Authelia: "We are now OpenID Certified"](https://www.authelia.com/blog/we-are-now-openid-certified/)
