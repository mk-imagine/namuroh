# ADR 0016: Dependency updates

**Status:** Accepted (2026-12-12). Proposed the same day. **Revised 2026-12-12:** `dependabot.yml` is in place, weekly, with GitHub Actions updates grouped; Oracle Free is left to follow production by hand; Dependabot's PRs skip the PR-text check.
**Spike:** none. The bots' docs and source code were read on 2026-12-12; the findings are below.

## Context

Some dependencies are pinned on purpose, and each new release must arrive as its own PR, so CI tests it and a break is rolled back through that PR (#72):
- **The Rust `oracledb` crate,** a beta pinned exactly (`=26.0.0-beta.6` in Phase 0). CI runs the Rust service's database tests against the local Oracle container (ADR 0002).
- **Keycloak's image,** pinned by tag and index digest on quay.io (`quay.io/keycloak/keycloak:26.8.2@sha256:…`).
- **Oracle's driver files** `ojdbc17` and `orai18n`, fetched from Maven Central with `ADD --checksum=sha256:…`. The two move together. CI tests Keycloak's upgrade itself, and rollback restores Keycloak's schema first (ADR 0004).

Later the repo also holds GitHub Actions workflows, Go modules, a Python service and TypeScript (ADR 0012).

## Decision

**Dependabot updates everything it supports,** from `.github/dependabot.yml`:
- `docker` for every Dockerfile's `FROM` (tag and digest, quay.io included), `gomod`, `pip` (`requirements.in` compiled with hashes by pip-compile) and `github-actions`; `cargo` and `npm` as those services arrive. Each service or tool adds its folders to the file when it arrives.
- One PR per dependency, so a break is reverted alone. **GitHub Actions updates come as one PR,** since they're low-risk.
- **Weekly,** on Monday mornings, Pacific time. Dependabot holds each new release back by its default 3 days.
- **Oracle Free isn't updated by Dependabot.** The local image follows the release production runs (ADR 0001), by hand. `compose.yaml` gets the `docker-compose` ecosystem, with Oracle Free ignored, once it holds an image Dependabot should update, such as Redis's.
- **Dependabot's PRs skip the PR-text check,** since their text is Dependabot's, not the template's. The check's job still runs, so the required `pr-text` check passes.
- Its PRs' CI runs get a read-only token and no secrets, and they need none: the database and Keycloak upgrade tests run against local containers, and `namuroh-dev`'s TLS check runs after the merge. No Dependabot secrets are added.

**A small workflow of the repo's own updates the two driver files,** which no free bot can do:
- Once a week, it reads Maven Central's metadata for `com.oracle.database.jdbc:ojdbc17` and `com.oracle.database.nls:orai18n`.
- When both have the same newer version, it downloads both jars, checks each against Central's published SHA-256, rewrites both `ADD --checksum` lines (URL and checksum), and opens one PR.
- It opens the PR with the workflow's own token (`contents` and `pull-requests` write; the repository setting that lets Actions create pull requests is on). That PR's CI waits for one approval click. Driver releases are rare; a GitHub App's token can remove the click later.

**Renovate isn't used.**

## Evidence

Read 2026-12-12 in the bots' docs and source. Several behaviors are documented only in source code, marked *source*.

| Dependency | Dependabot | Renovate, hosted (free) | Renovate, self-hosted in Actions |
|---|---|---|---|
| `oracledb` `=` beta | Updated, keeping `=`; any newer version, betas included (*source*: `wants_prerelease?` is true when the current version is a prerelease) | Updated; only betas of the same `x.y.z`, and the stable release, unless `ignoreUnstable` is off | As hosted |
| quay.io `tag@digest` | Tag and digest updated; public registries need no config (*source*) | Supported | Supported |
| `ADD --checksum` jars | Not supported: only `FROM` lines are parsed. Its `maven` ecosystem would bump a `pom.xml`, but nothing recomputes a SHA-256 pin | The URL can be rewritten, but the maven datasource gives no digest, and free users can't run `postUpgradeTasks`: the old checksum would break the build | Supported, with a regex manager, an allowed checksum script and `groupName` |
| GitHub Actions | Supported | Supported | Needs an App or a personal token with the `workflow` scope |

Also found:
- Dependabot's jobs use no Actions minutes, and work on private repositories without a paid plan. Its PRs' runs are treated like forks': read-only token, and only Dependabot's own secrets.
- Dependabot holds new releases back by a default cooldown of 3 days. Release dates come only from Docker Hub, so quay.io images aren't held back.
- Renovate's hosted app asks for write access to code, issues, pull requests, checks and workflows.
- With the workflow's own token, GitHub creates a PR's runs in an approval-required state; an App's or a personal token lets them run automatically.

Checked 2026-12-12, for the file itself: it passes `check-jsonschema`'s Dependabot schema (0.40.0), which fails a copy with a wrong interval. GitHub's docs don't say how Dependabot keeps pip-compile's hashes, which Python it compiles with, or which compose files its `docker-compose` ecosystem reads; the first `pip` PRs show the first two.

## Consequences

- **Two mechanisms, not one:** Dependabot, and the workflow for the driver files. The workflow is a short script, the same one self-hosted Renovate would have needed.
- **Bot PRs never see secrets.** If a test on a bot PR ever needs one, it goes in Dependabot's own store, decided then.
- **A driver PR waits for a click** before its CI runs.
- **#72 closes in Stage 1,** once each mechanism has opened a PR and CI ran the matching test on it.

## Alternatives considered

- **Renovate, hosted:** wide write access, and the driver files still unsolved on the free plan.
- **Renovate, self-hosted in Actions:** covers everything, but needs a GitHub App or a personal token with the `workflow` scope, its runs use Actions minutes, and the checksum script is still ours.
- **A `pom.xml` for the driver files, updated by Dependabot:** bumps the version, but drops the SHA-256 pin or leaves it wrong.
- **Updating the driver files by hand:** easily forgotten; ADR 0004 wants each release as a PR.

## Open for Phase 1

- **The driver workflow,** with Keycloak's image (#86).
- **Which driver version to follow:** the newest on Maven Central, or the one Keycloak's database guide names (23.26.2.0.0 for Keycloak 26.8.2).
