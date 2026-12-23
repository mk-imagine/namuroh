# ADR 0016: Dependency updates

**Status:** Accepted (2026-12-12). Proposed the same day. **Revised 2026-12-12:** `dependabot.yml` is in place, weekly, with GitHub Actions updates grouped; Oracle Free is left to follow production by hand; Dependabot's PRs skip the PR-text check. **Revised 2026-12-13** (proposed and accepted the same day): the driver files follow the version Keycloak names, and move in Keycloak's own upgrade PR (#86, #72). **Revised 2026-12-14** (proposed 2026-12-13): the driver tooling built (#72); keycloak-config-cli's release follows Keycloak's. **Revised 2026-12-14** (proposed and accepted the same day): the cooldown skips images outside Docker Hub, named. **Revised 2026-12-16** (proposed and accepted the same day): CI checks that `dependabot.yml` lists every manifest's folder; the driver commit says `[dependabot skip]` (#72). **Revised 2026-12-18** (proposed and accepted the same day): monthly, with each ecosystem's minor and patch updates grouped, to cut CI's Actions minutes. **Revised 2026-12-22** (proposed and accepted the same day): the browser test's image installs its browser from its pinned `playwright` pip package, on a plain Python base, so Playwright has one version and one Dependabot PR moves it (#243, #264).
**Spike:** none. The bots' docs and source code were read on 2026-12-12; the findings are below. For the 2026-12-22 revision, the playwright-pairing spike: results in `spikes/playwright-pairing/README.md`; its code is under the tag `archive/spike-playwright-pairing`.

## Context

Some dependencies are pinned on purpose, and each new release must arrive as its own PR, so CI tests it and a break is rolled back through that PR (#72):
- **The Rust `oracledb` crate,** a beta pinned exactly (`=26.0.0-beta.6` in Phase 0). CI runs the Rust service's database tests against the local Oracle container (ADR 0002).
- **Keycloak's image,** pinned by tag and index digest on quay.io (`quay.io/keycloak/keycloak:26.8.2@sha256:…`).
- **Oracle's driver files** `ojdbc17` and `orai18n`, fetched from Maven Central with `ADD --checksum=sha256:…`. The two move together. CI tests Keycloak's upgrade itself, and rollback restores Keycloak's schema first (ADR 0004).

Later the repo also holds GitHub Actions workflows, Go modules, a Python service and TypeScript (ADR 0012).

## Decision

**Dependabot updates everything it supports,** from `.github/dependabot.yml`:
- `docker` for every Dockerfile's `FROM` (tag and digest, quay.io included), `gomod`, `pip` (`requirements.in` compiled with hashes by pip-compile) and `github-actions`; `cargo` and `npm` as those services arrive. Each service or tool adds its folders to the file when it arrives; CI's `dependabot` job fails a PR whose `Dockerfile`, `go.mod`, `Cargo.toml`, `requirements.in` or `package.json` folder isn't listed, or whose listed folder has no such manifest (revision 2026-12-16).
- **Each ecosystem's minor and patch updates come as one PR** (revision 2026-12-18; one PR per dependency before), and **each major update as its own**, so a breaking change is still reverted alone. **Keycloak's image and keycloak-config-cli stay out of the docker group:** a Keycloak upgrade, its driver commit and its pre-upgrade backup stay a PR of their own (ADR 0004). **GitHub Actions updates come as one PR,** as before.
- **Monthly,** on the 1st, at 06:00 Pacific time (revision 2026-12-18; weekly on Mondays before). Dependabot holds each new release back by its default 3 days.
- **Oracle Free isn't updated by Dependabot.** The local image follows the release production runs (ADR 0001), by hand. `compose.yaml` gets the `docker-compose` ecosystem, with Oracle Free ignored, once it holds an image Dependabot should update, such as Redis's.
- **Dependabot's PRs skip the PR-text check,** since their text is Dependabot's, not the template's. The check's job still runs, so the required `pr-text` check passes.
- Its PRs' CI runs get a read-only token and no secrets, and they need none: the database and Keycloak upgrade tests run against local containers, and `namuroh-dev`'s TLS check runs after the merge. No Dependabot secrets are added.

**The driver files follow Keycloak** (revision 2026-12-13; ADR 0004). Their version is always the one Keycloak's own `pom.xml` names for the release in the Dockerfile's `FROM` line (its `oracle-jdbc.version` property), never simply the newest on Maven Central. They move in Keycloak's upgrade PR, so CI's upgrade test runs on the pair Keycloak tested. Two parts:
- **A check in CI,** on every PR that touches `services/keycloak/`: it reads the Keycloak tag from the `FROM` line, reads `oracle-jdbc.version` from Keycloak's `pom.xml` at that tag, and fails when the Dockerfile's driver version differs. A Keycloak upgrade can't merge with the old driver.
- **A small workflow of the repo's own** updates the driver files on Dependabot's Keycloak PR, which no free bot can do. When such a PR changes the `FROM` line, it reads the new version the same way, downloads both jars from Maven Central, checks each against Central's published SHA-256, rewrites both `ADD --checksum` lines (URL and checksum), and pushes one commit to the PR's branch.
  - Dependabot's PRs get a read-only token, so the workflow runs on `pull_request_target`, from `main`'s copy of the workflow, with `contents: write`. That trigger is safe only while the workflow keeps three guards, so each is stated here:
    1. **It runs for Dependabot's PRs only:** the PR's author must be `dependabot[bot]`, so a PR that edits the Dockerfile by hand never triggers it.
    2. **The tag is untrusted text until checked:** it must match a strict version pattern (such as `26.8.2`) before it goes into a URL or a command.
    3. **It never checks out or runs the PR's code,** and never puts a PR's fields into a shell command through `${{ … }}`; values go through environment variables.
  - A commit pushed with the workflow's token doesn't start CI on its own, so the PR's CI then waits for one click to run again. Keycloak's releases are about monthly; a GitHub App's token can remove the click later. The commit says `[dependabot skip]`, since Dependabot otherwise stops rebasing a PR once another commit is pushed to it; Dependabot then rebases over the commit, and the workflow pushes it again (revision 2026-12-16).
  - If the new release names the same driver version, the workflow does nothing.

**Playwright has one version, its pip package's** (revision 2026-12-22; #243, #264). The browser test's image (`tools/browser`) is built on `python:3.15-slim-trixie` by digest, the other Python tools' base, not on `mcr.microsoft.com/playwright/python`. Its build installs `requirements.txt`, whose hash-pinned `playwright` names the browser build it launches, then runs `playwright install --with-deps --only-shell chromium`, which downloads that build and the Debian packages it needs. A Dependabot pip PR then moves the package and its browser together, and the docker ecosystem moves only the Python base.
- Before, the image's tag held the browsers and the pip pin held the package, in two ecosystems' groups. Dependabot moved the image alone (#243), and every browser test failed with "Executable doesn't exist"; #264 moved both by hand.
- `libatomic1` is installed first: from Playwright 1.65 the package's bundled Node.js needs it on Linux, and `--with-deps` runs on that Node.js, so it can't install it.
- The image adds `curl` and a `pwuser` user, as the Playwright image had: `test.sh` runs `curl` in it and gives the state volume to `pwuser`.
- `dependabot.yml` doesn't change: `/tools/browser` stays in the docker entry, now for the Python base, and in the pip entry, now Playwright's only version.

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
- Dependabot holds new releases back by a default cooldown of 3 days. Release dates come only from Docker Hub, so images from other registries aren't held back (revision 2026-12-14): quay.io (Keycloak), gcr.io (distroless) and mcr.microsoft.com (Playwright, the browser test's, until revision 2026-12-22). Dependabot's first Monday run, 2026-12-14, logged "No verified registry publication date source" for each, and opened a Keycloak digest update (#132) the day the digest appeared. Where release dates were known, the cooldown applied: a Go module two days old was held back, and so was a new Caddy tag on Docker Hub.
- Renovate's hosted app asks for write access to code, issues, pull requests, checks and workflows.
- With the workflow's own token, GitHub creates a PR's runs in an approval-required state; an App's or a personal token lets them run automatically.

Checked 2026-12-12, for the file itself: it passes `check-jsonschema`'s Dependabot schema (0.40.0), which fails a copy with a wrong interval. GitHub's docs don't say how Dependabot keeps pip-compile's hashes, which Python it compiles with, or which compose files its `docker-compose` ecosystem reads; the first `pip` PRs show the first two.
- Dependabot stops rebasing a PR once extra commits are pushed to it, unless their messages say `[dependabot skip]` (GitHub's docs, "Managing pull requests for dependency updates", read 2026-12-16).
Checked 2026-12-22, for Playwright (`spikes/playwright-pairing/`, on arm64 Linux):
- **One version on a plain Python base works:** `tools/browser/test.sh` passes, from an empty stack, with the image built on `python:3.12-slim-trixie` in the spike and on `python:3.15-slim-trixie` as adopted: the 35 browser tests (27, 1 and 7) and every check around them. On 3.15 the image is 1.42 GB on disk and 377 MB compressed, against 3.80 GB and 1.09 GB for the Playwright image's, and its base is a 54 MB download, against 1.03 GB. In the spike, cold builds on 3.12 took 53 to 101 s, against 61 to 105 s for the Playwright image, on a loaded host. The browser build comes from Playwright's CDN (134 MB for the headless shell), and Playwright checks no checksum for it.
- **A multi-ecosystem group wouldn't hold the pair:** GitHub's docs give one PR per group, for version updates only, but each ecosystem still picks its own newest version. `playwright` 1.66.1 reached PyPI at 15:22 UTC on 2026-12-18, the `v1.66.1-noble` image was built 30 minutes later, and Dependabot opened #243 13 hours after that: the pip release was inside its cooldown, the image, with no publication date, had none, so a group would have carried the image alone.
- **Nothing local can try a multi-ecosystem group:** the Dependabot CLI (v1.99.0) runs one ecosystem per job, with a flag that only skips ungrouped updates; GitHub's backend joins the PRs. Its updater and proxy images are amd64-only, and the spike's host is arm64. A real trial needs a scratch repository.
- **A check that the `FROM` tag and the pin agree** fails #243's change and passes `main` as it was, on the Playwright image, in milliseconds (the playwright-pairing spike's `check_pairing.py`, under the tag `archive/spike-playwright-pairing`). Not adopted: with one version there's nothing to compare.
- First runs: a cargo update in the gateway (#116); Dependabot's Keycloak digest PR (#132) ran the driver workflow, which found the driver matching, and CI's `keycloak` job, with the driver check and the upgrade test passing. No Keycloak release has yet changed the driver.

## Consequences

- **A grouped PR is tested as a whole** (revision 2026-12-18). CI runs every job its paths touch. If a break shows up after merging, the group is reverted whole, and the culprit is ignored or pinned in `dependabot.yml` until it's fixed.
- **Updates wait up to a month.** Security updates don't follow the schedule: Dependabot opens them when an advisory appears, if security updates are on in the repository's settings.
- **The cost this saves:** each Dependabot PR runs about 26 billed CI minutes (the browser test, conformance and the gateway among them), plus a release when it merges. In December 2026, before this revision, CI on PRs took about 770 minutes of run time over 81 runs.
- **Two mechanisms, not one:** Dependabot, and the workflow for the driver files. The workflow is a short script, the same one self-hosted Renovate would have needed.
- **Bot PRs never see secrets.** If a test on a bot PR ever needs one, it goes in Dependabot's own store, decided then.
- **A Keycloak PR whose driver changes waits for a click** before its CI runs again.
- **Driver fixes released between Keycloak releases wait for Keycloak's next release,** about a month at most. A driver release that fixes a security problem can still be taken by hand, as a PR that changes the driver alone; the CI check then fails, so that PR states why it differs from Keycloak's version.
- **The browser test's build fetches its browser** (revision 2026-12-22): the headless shell from Playwright's CDN and about 120 Debian packages from Debian's archive, on each CI run, where it pulled one 1.03 GB image from mcr.microsoft.com. Neither is pinned by digest: the browser build is the one the hash-pinned package names, fetched over TLS, and the packages are the archive's current ones, as for `tools/migrate`'s `git`. The image is test-only: no release or deploy reads it. An outage of the CDN or the archive fails the `browser` job, as an outage of mcr.microsoft.com would have before.
- **Playwright's releases arrive in the monthly pip group PR,** which runs the `browser` job, held back 3 days like any PyPI release. The docker group moves the Python base, as for the other Python tools.
- **The browser test runs on Debian 13,** like the repo's other images, not on the Playwright image's Ubuntu 24.04. Playwright supports both, on arm64 too.
- **#72 closes in Stage 1,** once each mechanism has opened a PR and CI ran the matching test on it. No service pins `oracledb` yet (the gateway uses no database), so its first PR waits for the first Rust database service; that part moves to that service's issue.

## Alternatives considered

- **Renovate, hosted:** wide write access, and the driver files still unsolved on the free plan.
- **Renovate, self-hosted in Actions:** covers everything, but needs a GitHub App or a personal token with the `workflow` scope, its runs use Actions minutes, and the checksum script is still ours.
- **A `pom.xml` for the driver files, updated by Dependabot:** bumps the version, but drops the SHA-256 pin or leaves it wrong.
- **Updating the driver files by hand:** easily forgotten; ADR 0004 wants each release as a PR.
- **For Playwright, a multi-ecosystem group** of the browser test's docker and pip entries (revision 2026-12-22): one PR, but each ecosystem picks its own version, and the cooldown holds the PyPI release while the mcr image moves at once, as in #243. It can't be tried without a scratch repository.
- **For Playwright, a workflow that recompiles `requirements.txt` on Dependabot's image PR,** as the driver workflow does for Keycloak: a second `pull_request_target` workflow with write access, and a click before CI runs again, for what one Dockerfile line now does.
- **For Playwright, a CI check that the `FROM` tag and the pin agree, alone, or ignoring `playwright` in the pip entry:** a mismatched PR would fail in seconds rather than the `browser` job's 10 minutes, but each release would still be paired by hand.
- **Following the newest driver on Maven Central,** with a weekly workflow opening its own PRs (this ADR before its 2026-12-13 revision): it would run pairings Keycloak never tested, through a second stream of PRs, for little gain.

## Open for Phase 1

- **The driver workflow and its CI check** (#72). *Built (revision 2026-12-13):* `tools/keycloak-driver/driver.py` (`check` and `update`), the check in CI's `keycloak` job, and `.github/workflows/keycloak-driver.yml`. Central publishes a SHA-256 beside each driver jar from 23.26.2 on; `update` refuses a jar without one. Not yet seen on a real Dependabot PR: #72 stays open until one arrives.
- **keycloak-config-cli follows Keycloak too** (ADR 0004, #20): its tag names the Keycloak release it was tested against (`6.6.0-26.8.1`). Dependabot updates it, but nothing yet checks that its release matches Keycloak's.
- **The `oracledb` pin's first PR** (#72): the first Rust service that pins it lists its folder in `dependabot.yml` (CI checks) and runs its database tests against Oracle Free in its own CI job, whose paths include its `Cargo.toml` and `Cargo.lock`.
- **Which driver version to follow.** *Decided (revision 2026-12-13):* the one Keycloak's `pom.xml` names.
- **A driver differing from Keycloak's on purpose,** as in a security fix taken by hand: how the CI check lets such a PR through. Not designed yet.
- **Playwright's first release after the 2026-12-22 revision:** its pip group PR passes the `browser` job with no edit by hand, and the job's time with the new image is noted.
