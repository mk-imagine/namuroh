# ADR 0011: CI and releases

**Status:** Accepted (2026-12-11). Proposed the same day. **Revised 2026-12-14** (proposed and accepted the same day): the release workflow built (#91).
**Spike:** the CI spike (#67). Results in `spikes/ci/README.md`.

## Context

Phase 0's plan left CI to Phase 1, with a working plan (open question 4): tests and image builds on GitHub's hosted runners; images released to GitHub's container registry by digest, with build attestations; and a small service on the VM that verifies and pulls each release, holding only a read-only registry token.

Two places are ruled out:
- **The production VM.** CI runs every pushed branch, the agents' unreviewed ones included, so a runner there would run that code beside production's credentials. A heavy run would also compete with production for memory.
- **namurim,** which never holds production credentials (ADR 0001).

The repository is private and owned by a personal account on the Pro plan, with no payment method on file. The VM is arm64 (ADR 0001).

## Decision

**Where CI runs.** On GitHub's hosted runners. Builds and tests use the standard arm64 runner (`ubuntu-24.04-arm`), the VM's own architecture, so images build natively with no cross-compiler or emulation.
- Actions are pinned by commit SHA. Workflows default to `contents: read`, and each job widens only what it needs.
- Every PR runs the checks Stage 1 adds (#82), beside the PR-text check.

**Releases.**
- After a merge to `main`, CI builds each changed image and pushes it to GitHub's container registry (`ghcr.io/mk-imagine/<name>`) with the workflow's own token.
- **A release is a digest.** Tags are labels for people; deploys name images only by digest.

**Signing: cosign with a key pair.** GitHub's build attestations aren't available here: "Feature not available for user-owned private repositories." Instead:
- CI signs each released image with cosign, using a private key and its password kept as secrets of a GitHub environment, `release`. **Only `main` may use that environment**, so no other branch's workflow can sign.
- **Signatures stay off Sigstore's public log.** In cosign 3, signing with a key uploads to the public log by default; an empty signing config (no Fulcio, Rekor or timestamp service) turns that off. Each signature is stored in the registry beside its image.
- **Each signature is bound to `main`** (decided 2026-12-11). CI records the commit and the branch in the signature as cosign annotations (`-a`), so a valid signature also says where the image was built.
- The public key is committed in the repository, and installed on the VM.

**The VM** holds the public key, and a classic token with only `read:packages`. Before deploying a digest, the deployer (#92) verifies its signature with the public key (`cosign verify --key … --insecure-ignore-tlog=true`), and checks that the signature's annotations name `main`. It refuses an image without a valid signature from `main`.

**As built** (revision 2026-12-14, #91; `.github/workflows/release.yaml`, `tools/release/`):
- **What a push releases:** each image whose paths changed (`tools/release/images.json`), or every image on a manual run. Images go to `ghcr.io/mk-imagine/namuroh-<name>`, tagged `sha-<commit>` and `main` for people; the digest is the release.
- **The annotations** are `commit=<sha>` and `ref=refs/heads/main`. `tools/release/verify.sh` accepts only `ref=refs/heads/main`, and a given commit when asked; the deployer uses the same script.
- **The workflow is off until the repository variable `RELEASE_ENABLED` is true.** A workflow naming an environment that doesn't exist makes GitHub create it with no branch rule, so nothing names `release` before it exists, restricted to `main`, holding the key's secrets.
- **cosign 3.1.6 runs in Docker,** pinned by digest, as whoever owns the caller's files, so the same scripts work on CI's rootful runners and under rootless Docker.

## Evidence

The CI spike, 2026-12-11, on this repository:

| Check | Result |
|---|---|
| The arm64 runner | Runs for this private repository: aarch64, 2 CPUs, 7.9 GB. A small Go image built and pushed in 25 s; the whole job took 46 s |
| A cross-build on an amd64 runner | Also works for Go, with no emulation: 33 s to build and push, 67 s for the job |
| Pushing by digest with the workflow's token | Works |
| GitHub's build attestations | Refused: "Feature not available for user-owned private repositories. To enable this feature, please make this repository public." Nothing reached the public log |
| Signing with the environment's key | Works; nothing reached the public log (Rekor holds no entry for the digest) |
| The same workflow from another branch | Refused before any step ran: "Branch "spike/ci-other" is not allowed to deploy to spike-release due to environment protection rules." |
| From outside GitHub, with a `read:packages` token | Pulled and ran the image by digest; cosign verified its signature; it refused an unsigned image ("no signatures found") |
| The same token, pushing or reading code | Refused both: "The token provided does not match expected scopes", and HTTP 404 |

**The release scripts** (revision 2026-12-14), against a throwaway registry and throwaway keys, with cosign on a Docker network with no internet, so signing couldn't reach the public log: a release signed for `main` and a commit verifies; another commit, another key, an unsigned image and a signature recording another branch are each refused for that reason, as are a tag in place of a digest and a wrong password.

## Consequences

- **Runner time comes from one monthly allowance for the whole account:** Pro includes $18 of compute a month for private repositories, about 3,600 minutes on arm64 at $0.005 a minute (GitHub's billing docs, read 2026-12-11). With no payment method, CI stops when it's used up, until the next month. namuroh's use is small (14 minutes in December, read on 2026-12-11), but other repositories share the allowance: `dev-infra` used 1,073 minutes in the same days.
- **The registry costs nothing today.** GitHub says container storage and bandwidth are currently free, and promises at least a month's notice before that changes.
- **Two secrets stand between an attacker and production's images.** Pushing a malicious release takes both the signing key and a token that can write packages; either alone is not enough.
- **The signing key is long-lived.** It needs a rotation procedure, and a plan for its loss: a new pair, with the new public key on the VM.
- **The VM's token reads more than namuroh.** A classic `read:packages` token reads every container package of the account. Today the only private one is namuroh's. It can't push, or read code. If other private images appear, the alternative is Oracle's registry in the `namuroh` tenancy: the VM pulls through its instance principal with no stored token, and CI holds a push-only credential for that tenancy.
- **Any workflow on `main` can use the `release` environment,** so changes to workflows go through PRs, under `main`'s ruleset.
- **Public-log checks are off by design.** Verification skips the transparency log (`--insecure-ignore-tlog=true`), and cosign warns about it each time. The public key is the trust.

## Alternatives considered

- **GitHub's build attestations,** the plan's choice. Not available to a user-owned private repository.
- **cosign's keyless signing.** No key to manage, but every signature goes into Sigstore's public log, naming the repository and the workflow.
- **Digests from a reviewed source, unsigned.** The VM would deploy only digests listed on `main`. No key to manage, but recording each release on `main` adds a manual merge per release, or extra machinery.
- **Making the repository public,** where attestations work for free. Everything in it would become public.
- **Moving the repository into an organization.** Untested whether an organization's private repositories get attestations without Enterprise Cloud.
- **Cross-building on amd64 runners.** Works for Go, at a slightly higher per-minute rate. The fallback if arm64 runners become unavailable; Rust would then need a cross toolchain.

## Open for Phase 1

- **Which digest the deployer deploys,** and how it learns of a new release (#92): the newest signed image with a given tag, or a release record.
- **Runbooks:** rotating the signing key, and the VM's token; and what to do if either leaks.
- **The token's expiry,** and a reminder before it lapses.
- **Build caching,** and the Rust gateway's build time on arm64 runners.
- **The shared allowance:** whether to watch the account's monthly usage, so other repositories can't use up namuroh's CI late in a month.
