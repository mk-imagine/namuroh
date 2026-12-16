# namuroh — Phase 2: The first services and features

**Status:** Draft, 2026-12-16. Not yet accepted: the open questions below need answers first.
**Goal:** Build the first real services, one in each of the other three main languages (Rust, TypeScript, Python), and the first features users see, on the platform Phase 1 built. Each new language arrives with everything a service in it needs: token checks, a contract server, a pool within its session cap, its migrations, and the conformance suite passing.

---

## Why this order

Phase 1 proved the platform with one Go service. A new language still brings its own risks: a token library (#39), a contract server (#44), and how its pool holds sessions (ADR 0010). A new feature brings a data model. v1's lesson was to settle the data model before building on it (Phase 0, "Why Phase 0 exists"). So each stage adds one language with one real service, and its feature's data model is decided first.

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
| Features and the other three languages come in Phase 2, each language with its first real service | 2026-12-11 (Phase 1) |
| All data lives in Oracle Autonomous Database (Always Free), one schema per service | 2026-12-07 (Phase 0) |
| Services identify a user by `namuroh_uid`, check tokens against Keycloak's published keys, and read only the claims contract | ADRs 0005, 0007 |
| Every service's API is a contract, with generated types (ADR 0008). The first service with a second contract settles #42, #43 and #45 | 2026-12-11 (Phase 1) |
| Sessions are allocated on demand within the 30. Each service user's cap is set by its profile, and CI checks the total (ADR 0010) | 2026-12-11 |
| `whoami` exists to prove the platform, and can be deleted later | 2026-12-11 (Phase 1) |
| No standing staging environment | 2026-12-12 (Phase 1, #66) |
| No scheduled VM backups; the VM is rebuilt instead | 2026-12-16 (#69) |
| The public site is a single-page app, served as a service of its own | 2026-12-16 |
| `whoami` stays, as the platform's canary: the drill's sign-in check and the conformance suite's reference service. It holds no sessions while idle | 2026-12-16 |
| The session budget for four or more services is settled in Stage 0, by measurement, before the first Python or TypeScript service | 2026-12-16 |
| v1's discussion-session assignment is not an early feature; it will be redesigned from scratch | 2026-12-16 |

---

## Stages

Each stage ends in production, with the platform's checks covering it: backups, the drill's fingerprint, the session budget and the alarms.

### Stage 0 — Decisions

- **The features, and the order to build them** (open question 1). For each, its data model as a migration, and its contract, before any handler.
- **Which language serves which feature** (open question 2).
- **The session budget, again** (decided 2026-12-16: settled here, by measurement). Every service takes its cap from the 30 (ADR 0010). Python's and Node's pools keep idle sessions, where Rust's and Go's hand them back. So the budget, not the VM, likely limits how many services run at once. A spike measures what one Python and one Node pool hold against Oracle Free, idle and busy. Then the budget is planned for every Phase 2 service, with Keycloak, the runner and the backup. If it doesn't fit, choose between pooled sessions (ADR 0010's DRCP option) and a second database, before Stage 1.
- **Rust and TypeScript token libraries** (#39), and whether TypeScript at a trust boundary needs a runtime validator (#48).
- **Contract servers in Rust and TypeScript** (#44).
- **CI's images off Docker Hub,** or through a mirror, if pulls keep failing.

### Stage 1 — The first Rust service

Its pool and retry (#12, #62 for Rust), its contract server, token checks from the conformance suite (ADR 0007), its schema and migrations, and its budget line. The Rust driver is a beta, pinned exactly (ADR 0002), and Dependabot proposes each release (#72).

### Stage 2 — The first TypeScript service

The same list, in TypeScript. Its pool keeps idle sessions, so its cap is planned to hold them.

### Stage 3 — The first Python service

The same list, in Python. Its pool also keeps idle sessions.

### Stage 4 — The public site

What users see at `namuroh.com`: a single-page app, served as a service of its own (decided 2026-12-16), calling the services' contracts through the gateway with types generated from them (ADR 0008). To settle: the framework, how the gateway serves it beside the API, and its browser tests.

Stages 1–3 can run in any order, and two can run at once if their features don't share a data model.

---

## Carried from Phase 1

These stay in the `Later` milestone unless a stage needs them:
- **Operations:** the in-place restore runbook (#184), and in-place restores inside the drill (#182). Also overlapping deploys (#65) and a copy of backups outside `namuroh` (#58). Data-volume backups stay a possible future feature (#180).
- **Keycloak:** many users (#23), its manual migration strategy (#22), audiences through groups (#27), and a profile lookup if a feature needs names or emails (#28).
- **Checks:** proxy authentication for schema owners (#18), locking `db_backup` (#53), old addresses after a restore (#55), and console tools' sessions (#63). Also the gateway's unexplained mutation-test failure (#113).

---

## Phase 2 exit criteria (draft)

- One service each in Rust, TypeScript and Python runs in production beside `whoami`, each with:
  - its own schema;
  - its contract served and generated;
  - its tokens checked by the conformance suite;
  - its cap in the session budget.
- The first features chosen in Stage 0 work for a signed-in user at `namuroh.com`, tested end to end in a browser in CI.
- Every new schema is in the nightly backup and the drill's fingerprint. The drill still passes.
- Spending stays at $0.
- A Phase 3 plan, drafted from what Phase 2 learned.

---

## Open questions

1. **Which features come first?** What v1 did that v2 should do first, and what's new. The plan's stages wait on this.
2. **Which language for which feature?** Or is it one stage per language whatever the feature, as above?
3. **The public site.** *Decided 2026-12-16:* a single-page app, served as a service.
4. **`whoami`.** *Decided 2026-12-16:* kept.
5. **The budget's headroom.** *Decided 2026-12-16:* settled in Stage 0, by measurement.
