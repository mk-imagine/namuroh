# Spike: where CI runs (#67)

**Status:** Running, 2026-12-11
**Issue:** #67. Its answer shapes Stage 1's CI (#82) and Stage 4's releases (#91) and deployer (#92).

## The question

Phase 0's working plan (open question 4): tests and image builds on GitHub's hosted runners, images released to GitHub's container registry by digest with build attestations, and a small service on the VM that verifies and pulls each release with only a read-only token. Not on the production VM, and not on namurim.

What that plan assumes, and this spike checks:

1. **A hosted arm64 runner** (`ubuntu-24.04-arm`) runs jobs for this private repository, and at what cost in Actions minutes.
2. **Or a cross-build:** an amd64 runner builds the arm64 image without emulation, and how its time compares.
3. **Pushing by digest:** a workflow pushes to GitHub's container registry with only its own `GITHUB_TOKEN`.
4. **Attestations on a private repository** under this account's plan: `actions/attest-build-provenance` signs the build.
5. **From outside GitHub,** a read-only credential pulls the image by digest and verifies its attestation. Which credentials can, and what else each can read.

## Pass

Questions 3, 4 and 5 answered yes, and at least one of 1 and 2 builds the image in reasonable time. If 4 or 5 fails, the spike records the alternatives instead of choosing one.

## Run

The workflow `.github/workflows/spike-ci.yaml` runs on every push to `spike/ci`. It builds `app/` (a Go program that prints its platform) for arm64 both ways, pushes each to `ghcr.io/mk-imagine/namuroh-spike-ci` by digest, and attests each.

## Results

To be filled in.

## Not yet done

- The outside check (question 5).
- Rust: the gateway's cross-build is harder than Go's, which needs no C toolchain.
