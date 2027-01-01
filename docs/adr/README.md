# Architecture decision records

One file per decision, numbered in order. Each spike in `docs/PHASE_0_SPIKES.md` ends in one or more of these.

**Status:** *Proposed* means it was drafted from spike results and awaits review; *Accepted* means it was approved; *Superseded* points to the ADR that replaced it.

| # | Decision | Spike | Status |
|---|---|---|---|
| [0001](0001-database-version-and-connection-mode.md) | Database version and connection mode | S0 | Accepted |
| [0002](0002-database-access-per-language.md) | Database access per language | S1 | Accepted, revised 2026-12-28 (and by ADR 0022, 2026-12-19) |
| [0003](0003-migrations.md) | Migrations | S1, migrations | Accepted, revised 2026-12-23 |
| [0004](0004-sign-in-provider.md) | Sign-in provider, its configuration and its exit path | S2 | Accepted, revised 2026-12-23 |
| [0005](0005-token-contents.md) | Token contents, the claims contract | S3 | Accepted, revised 2026-12-17 |
| [0006](0006-gateway-responsibilities.md) | Gateway responsibilities | S3 | Accepted, revised 2026-12-18 (and by ADR 0020, 2026-12-17 and 2026-12-18; and by ADR 0022, 2026-12-19; and by ADR 0025, 2026-12-22 and 2026-12-31) |
| [0007](0007-per-service-auth-checklist.md) | The per-service auth checklist | S3 | Accepted, revised 2026-12-22 |
| [0008](0008-contracts-and-generated-types.md) | Contract format and generated types | S4 | Accepted, revised 2026-12-31 |
| [0009](0009-backups-and-restore-drills.md) | Backups and restore drills | S5 | Accepted, revised 2026-12-23 (and by ADR 0020, 2026-12-18; and by ADR 0022, 2026-12-19; and by ADR 0025, 2026-12-22 and 2026-12-31) |
| [0010](0010-connection-budget.md) | The connection budget | S1, S2, S5, DRCP, pool-sessions, quakes, py-service | Accepted, revised 2026-12-22 (and by ADR 0022, 2026-12-19; and by ADR 0025, 2026-12-22 and 2026-12-31) |
| [0011](0011-ci-and-releases.md) | CI and releases | CI | Accepted, revised 2026-12-23 |
| [0012](0012-repository-layout.md) | The repository's layout | none | Accepted, revised 2026-12-18 |
| [0013](0013-production-secrets.md) | Production's secrets | Secrets | Accepted; revised 2026-12-13 and 2026-12-14, and by ADR 0021, 2027-01-01 |
| [0014](0014-domain-dns-and-certificates.md) | The domain, DNS and certificates | none | Accepted, revised 2027-01-01 |
| [0015](0015-alert-channel.md) | The alert channel | alerts | Accepted, revised by ADR 0014, 2027-01-01 |
| [0016](0016-dependency-updates.md) | Dependency updates | playwright-pairing (revision 2026-12-22) | Accepted, revised 2026-12-22 |
| [0017](0017-front-door-and-admin-access.md) | Production's front door and admin access | none | Accepted, revised 2026-12-18 (and by ADR 0018, 2026-12-23) |
| [0018](0018-single-page-app-and-serving.md) | The single-page app, and how it is served | spa-serving | Accepted, revised 2026-12-23 (and by ADR 0020; and by ADR 0023, 2026-12-19 and 2026-12-29) |
| [0019](0019-pre-rendering-published-pages.md) | Pre-rendering published pages | prerender | Accepted, revised 2026-12-18 (and by ADR 0020, 2026-12-17, and ADR 0023, 2026-12-19; and by ADR 0024, 2026-12-20 and 2026-12-31; and by ADR 0026, 2026-12-30; its revision of 2027-01-01 proposed) |
| [0020](0020-pages-service-and-public-reads.md) | The pages service, and public reads through the gateway | none | Accepted, revised 2026-12-23 (and by ADR 0019, 2026-12-18; and by ADR 0022, 2026-12-19; and by ADR 0025, 2026-12-22 and 2026-12-31; and by ADR 0018, 2026-12-23) |
| [0021](0021-outbound-fetches.md) | Fetching outside data from production | quakes | Accepted, revised 2027-01-01, and by ADR 0025, 2026-12-22 and 2026-12-31 |
| [0022](0022-quake-watch-service.md) | The quake watch service, its fetch and its staleness alarm | quakes | Accepted, revised by ADR 0025, 2026-12-22 and 2026-12-31, and by ADR 0021, 2027-01-01 |
| [0023](0023-site-look-and-styles.md) | The site's look, and how its styles ship | site-look | Accepted, revised 2026-12-29 (and by ADR 0024, 2026-12-20; and by ADR 0026, 2026-12-30) |
| [0024](0024-quake-watch-screen.md) | Quake watch's screen, its map and its states | quakes-screen | Accepted, revised 2026-12-31 |
| [0025](0025-lottery-calculator.md) | The lottery calculator: its data, schema, math and slices | py-service, lottery-sales | Accepted, revised 2027-01-01 (and by ADR 0026, 2026-12-30) |
| [0026](0026-lottery-screen.md) | The lottery calculator's screen, its curve and its states | none | Accepted, revised 2027-01-01; revision proposed |
