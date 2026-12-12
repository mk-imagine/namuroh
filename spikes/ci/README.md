# Spike: where CI runs (#67)

> **Archived.** This spike's code (the workflow, the Go app, the public key and the empty signing config) is under the tag `archive/spike-ci` (`git checkout archive/spike-ci`), and isn't reused in v2. Its decision is ADR 0011. The workflow ran on pushes to the spike's branch, which is deleted, and its throwaway signing key and environment are deleted too, so it can't run again as it stands.

**Status:** Done, 2026-12-11. Passes with cosign in place of GitHub's attestations, which this repository can't have
**Issue:** #67. Its answer shapes Stage 1's CI (#82) and Stage 4's releases (#91) and deployer (#92).

## The question

Phase 0's working plan (open question 4): tests and image builds on GitHub's hosted runners, images released to GitHub's container registry by digest with build attestations, and a small service on the VM that verifies and pulls each release with only a read-only token. Not on the production VM, and not on namurim.

What that plan assumes, and this spike checks:

1. **A hosted arm64 runner** (`ubuntu-24.04-arm`) runs jobs for this private repository, and at what cost in Actions minutes.
2. **Or a cross-build:** an amd64 runner builds the arm64 image without emulation, and how its time compares.
3. **Pushing by digest:** a workflow pushes to GitHub's container registry with only its own `GITHUB_TOKEN`.
4. **Attestations on a private repository** under this account's plan: `actions/attest-build-provenance` signs the build. After run 1, decided instead: **cosign with a key pair** (below).
5. **From outside GitHub,** a read-only credential pulls the image by digest and verifies its attestation. Which credentials can, and what else each can read.

## Pass

Questions 3, 4 and 5 answered yes, and at least one of 1 and 2 builds the image in reasonable time. If 4 or 5 fails, the spike records the alternatives instead of choosing one.

## Run

The workflow `.github/workflows/spike-ci.yaml` runs on every push to `spike/ci`. It builds `app/` (a Go program that prints its platform) for arm64 both ways, pushes each to `ghcr.io/mk-imagine/namuroh-spike-ci` by digest, and attests each.

## Results

Run 1, 2026-12-11 (2026-12-12 UTC), one commit, both jobs in parallel:

| Question | Result |
|---|---|
| 1. A hosted arm64 runner | **Works** for this private repository: `ubuntu-24.04-arm`, aarch64, 2 CPUs, 7.9 GB. Its minutes didn't appear in the day's billing yet (billing lags); recheck |
| 2. A cross-build from amd64 | **Works** for Go with no emulation: the builder runs on amd64 and cross-compiles, and the final stage has no `RUN` |
| 3. Pushing by digest with `GITHUB_TOKEN` | **Works**, both ways |
| 4. Attestations | **Fail on this repository:** `Failed to persist attestation: Feature not available for user-owned private repositories. To enable this feature, please make this repository public.` Nothing reached the public Sigstore log: Rekor holds no entry for either digest |
| 5. The outside check | Not run: there is no attestation to verify, and pulling needs a credential with `read:packages`, which this machine's `gh` login lacks |

Times, from the job's steps:

| | Native arm64 | Cross-built on amd64 |
|---|---|---|
| Whole job | 46 s | 67 s |
| Build and push | 25 s | 33 s |
| Runner | aarch64, 2 CPUs, 7.9 GB | x86_64, 2 CPUs, 7.9 GB |

Digests: native `sha256:b2edec05…51030b`, cross-built `sha256:f8c8d5bf…08f9abc`, both in `ghcr.io/mk-imagine/namuroh-spike-ci`.

### Run 2: cosign with a key pair

Decided after run 1: sign with cosign and a key pair, with no public log. Run 2 tested it, with a throwaway key:
- The key pair was made locally in cosign's container. The private key and its password went straight into two secrets of a GitHub environment, `spike-release`, and were then deleted from disk. Only `cosign.pub` is in the repository.
- The environment allows one branch, `spike/ci`.
- Signing uses an empty signing config (`signing-config.json`): no Fulcio, no Rekor, no timestamp authority. In cosign 3 that is how key signing stays off the public log; `--tlog-upload` no longer exists.

| Check | Result |
|---|---|
| Sign the pushed image with the key from the environment | **Works.** The signature goes to the registry beside the image |
| Nothing in the public log | Rekor holds no entry for the signed digest |
| Verify with the public key, ignoring the log (`--insecure-ignore-tlog=true`) | **Passes** |
| Verify run 1's unsigned image | **Refused**, as it should be |
| The same workflow from another branch (`spike/ci-other`) | **Refused before any step ran:** `Branch "spike/ci-other" is not allowed to deploy to spike-release due to environment protection rules.` Environment branch rules work on this plan for a private repository |

### The outside check (question 5)

From the Mac, standing in for the VM, with a classic token holding only `read:packages` (7-day expiry). The login went into a temporary Docker config as plain auth, so a container could read it.

| Check | Result |
|---|---|
| Pull the signed image by digest, and run it | **Works:** `hello from linux/arm64` |
| cosign verifies the signed image with the public key | **Passes** (exit 0) |
| cosign verifies run 1's unsigned image | **Refused:** `no signatures found` (exit 10) |
| Push with the token | **Refused:** `The token provided does not match expected scopes` |
| Read the repository's code with it | **Refused** (HTTP 404) |
| What it can list | Every container package of the account. Today the only private one is this spike's; the rest are public images from `dev-infra` |

Fine-grained tokens weren't tried: GitHub's container registry takes classic tokens.

**Two traps on the Mac:** `docker login` stores the token in the macOS Keychain even with a separate `DOCKER_CONFIG`, because Docker's default credential store applies there too. A container then can't read it. Writing the config's `auths` entry directly avoids both.

## Findings

1. **A user-owned private repository can't have GitHub's artifact attestations.** Run 2 took the first alternative below. The plan's "by digest with build attestations" doesn't work as written here. The alternatives:
   - **Sign with cosign and a key pair,** with no public log: CI signs with a private key kept as an Actions secret, and the VM verifies with the public key. Signatures sit in the registry beside each image. The cost: a long-lived key to guard and rotate.
   - **Rely on digests alone:** the VM deploys only digests it reads from a reviewed source, such as a release file on `main`. No signatures; trust rests on that source and on `main`'s rules.
   - **Make the repository public,** where attestations work for free. Everything in it becomes public.
   - **Move it into an organization.** Untested whether an organization's private repositories get attestations without Enterprise Cloud.
   - **Not cosign's keyless signing:** it records each signature in Sigstore's public log, naming the repository and the workflow.
2. **arm64 runners work here,** so builds don't need a cross-compiler. Go cross-builds just as well; Rust's would need a cross toolchain. arm64 minutes also cost less: $0.005 a minute against $0.006, from the same $18 a month Pro includes (GitHub's billing docs, read 2026-12-11).
3. **Signing with a key, kept in a branch-restricted environment, works.** Only `main`'s release workflow would be able to sign, and the VM needs only the public key.
4. **The VM's pull token is broader than one repository.** A classic `read:packages` token reads every private container package of the account, and can't push or read code. Today that adds nothing private beyond namuroh's own images. If that changes, the alternative is Oracle's registry in the `namuroh` tenancy: the VM pulls through its instance principal with no stored token, and CI holds a push-only credential for that tenancy.

## Answer for #67

- **CI runs on GitHub's hosted runners, arm64** (`ubuntu-24.04-arm`): native to the VM's architecture, and the cheaper rate. Not on the VM, and not on namurim.
- **Releases go to GitHub's container registry by digest,** pushed with the workflow's own token.
- **cosign signs each release** with a key held in a GitHub environment that only `main` may use, with no public log. GitHub's attestations aren't available to a user-owned private repository.
- **The VM holds the public key and a classic `read:packages` token.** It verifies each image's signature before deploying its digest.

## Not yet done

- Recheck the arm64 runner's billed minutes once billing catches up.
- Rust: the gateway's cross-build is harder than Go's, which needs no C toolchain.
