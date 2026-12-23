# Spike: one Dependabot PR for Playwright's image and pip package (#243, #264)

> **Archived.** This spike's code is under the tag `archive/spike-playwright-pairing` (`git checkout archive/spike-playwright-pairing`), and isn't reused in v2. The Run steps below need that checkout.

**Status:** Run 2026-12-22 on namurim (arm64, rootless Docker 29.10.1, BuildKit 0.35.1), from `main` at `f79ff9d`. `main` moved to `ae5e676` during the run, which only archives other spikes; the check was run again there. Recommends candidate 2, adopted: ADR 0016, revised 2026-12-22, and `tools/browser/Dockerfile` on `python:3.15-slim-trixie` (see "Adopted" below).
**Issue:** follows #243 (closed) and #264 (merged).

## The question

`tools/browser` runs the browser test in `mcr.microsoft.com/playwright/python` (tag and digest in its Dockerfile, the `docker` ecosystem), and pins the `playwright` pip package in `requirements.in` and `requirements.txt` (the `pip` ecosystem). The image holds the browser builds; the package launches the builds its own release names. Dependabot moved the image alone (#243): `v1.66.1-noble` has `chromium_headless_shell-1260`, `playwright` 1.66.0 looks for `-1259`, and every browser test failed with "Executable doesn't exist". #264 moved both by hand. Which change makes one Dependabot PR move both?

## Candidates and results

### 1. A multi-ecosystem group: works on paper, not for this pair, and can't be tried locally

**GitHub's docs** (read from `github/docs` at `6df9ab5d`, 2026-12-22: the options reference, "Multi-ecosystem updates" and "Configuring multi-ecosystem updates"):
- Syntax: a top-level `multi-ecosystem-groups:` block names each group with its own `schedule`; each `updates` entry joins with `multi-ecosystem-group: <name>` and must list `patterns` ("Use `["*"]` to include all dependencies"). `milestone`, `commit-message`, `target-branch` and `pull-request-branch-name` are group-only: "Attempting to set these options at the ecosystem level will cause a configuration error." `assignees` and `labels` are merged from both levels.
- Result: "A single pull request is created containing updates from all ecosystems in the group", named for the group.
- Scope: the options reference marks `multi-ecosystem-groups` for version updates only (no security-updates mark, where `groups` has both).
- Availability: the pages are versioned for github.com, GHEC and GHES, with no preview label. They give no date, no list of supported ecosystems (examples name "npm, Docker, Python, and Terraform"), and nothing on how a group's entries interact with cooldown, `ignore`, `update-types`, or an ecosystem's own `groups`.

**The config** is `dependabot.multi-ecosystem.yml` here, a copy of `.github/dependabot.yml`: `/tools/browser` leaves the shared docker and pip entries, and its own docker and pip entries join a `browser` group (`patterns: ["*"]`, monthly, `commit-message` on the group). Checked:
- `check-jsonschema` 0.40.0, with its vendored Dependabot schema and with SchemaStore's `dependabot-2.0.json` of today: `ok -- validation done` for `main`'s file and for the copy. Both schemas define `multi-ecosystem-groups` and `multi-ecosystem-group`, and the vendored one refuses unknown top-level keys, so the keys are known, not merely let through. A schema can't say whether GitHub accepts the combination, though.
- `tools/dependabot/check_coverage.py`'s `problems()` against the copy and `main`'s tracked files: none; it reads `directory` as well as `directories`.

**Run locally? No.** GitHub's Dependabot CLI (`dependabot/cli` v1.99.0, 2026-12-10) reads a job file, never `dependabot.yml`. A job has one `package-manager`, plus a `multi-ecosystem-update: true` flag whose only effect in dependabot-core's updater is to skip ungrouped updates (`group_update_all_versions.rb`, at `5954570f`). Joining the ecosystems into one PR happens in GitHub's backend, which isn't public. So even where it runs, the CLI shows each ecosystem's half, never the combined PR. And it doesn't run here: `ghcr.io/dependabot/dependabot-updater-docker`, `-pip` and `ghcr.io/dependabot/proxy` are single-platform `linux/amd64` images, and this arm64 host runs no amd64 (`exec /bin/uname: exec format error`). Registering an emulator would change the host. A real test needs a scratch repository on GitHub: the owner's call.

**Why it wouldn't hold the pair anyway:** each ecosystem picks its own newest version. Dependabot holds a release back 3 days by its publication date, which PyPI gives and mcr.microsoft.com doesn't (ADR 0016's 2026-12-14 finding). #243's own timeline:

| Event | Time (UTC) |
|---|---|
| `playwright` 1.66.1 on PyPI | 2026-12-18 15:22 |
| `v1.66.1-noble` image created (its config's `created`) | 2026-12-18 15:52 |
| Dependabot opens #243, the image alone | 2026-12-19 04:09 |

13 hours in, the pip release was inside its cooldown and the image had none, so a group would have carried the image alone: the same break, in a group PR. A `cooldown: exclude: ["playwright"]` on the pip entry would narrow it to the 30 minutes between PyPI and the image, but nothing in the docs says how cooldown applies inside a group, and it can't be tried here.

### 2. Install the browser from the pinned pip package: works, `test.sh` passes

`plain-python.Dockerfile` builds `tools/browser` on `python:3.12-slim-trixie` (by digest; Python 3.12, which `requirements.txt` is compiled with and the Playwright image has). One `RUN`: `apt-get install libatomic1 curl`, `pip install --require-hashes -r requirements.txt`, `playwright install --with-deps --only-shell chromium`, then a `pwuser`. Playwright's version is then only in `requirements.txt`: the hash-pinned wheel's `browsers.json` names `chromium-headless-shell` revision 1260 (Chrome 161.0.8219.4), and `install` fetches exactly that build.

The first build failed: `playwright/driver/node: error while loading shared libraries: libatomic.so.1`. The package's bundled Node.js needs `libatomic1` on Linux from 1.65 (Playwright's "System requirements"), and `--with-deps` can't install it, because it runs on that Node.js. Installing it first fixes it.

| | Current (`playwright/python:v1.66.1-noble`) | Candidate 2 (`python:3.12-slim-trixie`) |
|---|---|---|
| Base image download, arm64, compressed | 1,027 MB | 43.6 MB |
| Built image, disk / compressed | 3.80 GB / 1.09 GB | 1.37 GB / 366 MB |
| Browsers in the image | Chromium, headless shell, Firefox, WebKit, ffmpeg (1.3 GB) | headless shell, ffmpeg (292 MB) |
| Downloaded at build, besides the base | pip wheels (56 MB) | Debian packages: 23 for `libatomic1` and `curl` (4.7 MB), 97 for Chromium (89.8 MB); pip wheels (56 MB); the headless shell's zip (134 MB) |
| Cold build, fresh BuildKit builder, two runs | 104.6 s, 60.7 s | 52.9 s, 100.6 s |
| OS | Ubuntu 24.04.5 | Debian 13 (trixie) |
| `chromium.launch()` | Chrome 161.0.8219.4 | Chrome 161.0.8219.4 |
| `tools/browser/test.sh`, the whole stack from empty | passes (#264's test plan: 27, 1 and 7 passed) | passes: 27, 1 and 7 passed, every check between and after (rate limit 20 of 25, Keycloak exposure, pages escapes and raw paths, robots.txt, 4 gateway refreshes, none refused), exit 0, 838 s on the loaded host |

The same Dockerfile on `python:3.15-slim-trixie`, the other Python tools' base (by the same digest, `b70a7fb3`), also builds (92 s, 1.42 GB, 377 MB compressed): Python 3.15.3 launches Chrome 161.0.8219.4 and collects all 35 tests. `test.sh` itself ran on 3.12 only.

Cold builds ran in a new `docker-container` builder, pruned before each run, so each pulled its base; the host's load average was 5 to 9 on 4 CPUs (other sessions' stacks), so the times are noisy. In the slower candidate run, unpacking and setting up the 97 packages (fonts most of all) took about 60 s of the step's 97 s; the downloads themselves took seconds. In CI the build is one step of `test.sh`, uncached, in a job of about 8 to 10 minutes (#243's failed `browser` job: 10 min; #264's: 8 min).

**What `--with-deps` needs, and how reproducible it is:**
- `apt-get`, as root, at build time: fine in a Dockerfile, which runs as root until `USER pwuser`. It installs whatever Debian's archive holds that day, like `tools/migrate`'s `git`, so two builds can differ by Debian's point releases. The base is pinned by digest.
- The browser build is fixed by the hash-pinned wheel, but its zip comes from Playwright's CDN (`cdn.playwright.dev/builds/cft/161.0.8219.4/linux-arm64/chrome-headless-shell-linux-arm64.zip`) over TLS with no checksum: the driver's registry code has none, and `browsers.json` carries none. Pinning it (`ADD --checksum` of the zip) would bring back a second version to keep in step, per architecture: the problem this candidate removes.
- Not reproducible bit for bit, then, where the Playwright image by digest is. For a test-only image (no release or deploy reads it), that seems the right trade.

### 3. A CI check that the tag and the pin agree: works, as a guard

`check_pairing.py` (standard library; no Docker or network) reads the `FROM` tag's version, `requirements.in`'s pin and `requirements.txt`'s pin, and exits 1 unless all three are equal. `test_check_pairing.py` has 6 offline tests: agreement, a tag without distro or digest, the image moved alone (#243), the package moved alone, `.in` and `.txt` apart, and another base image.

| Tree | Result |
|---|---|
| `main` (`f79ff9d`, and again at `ae5e676`), on the Playwright image | exit 0: 1.66.1, 1.66.1, 1.66.1 |
| #243's head (`f2e1187`) | exit 1: `FAIL: Playwright's versions disagree (Dockerfile FROM tag 1.66.1; requirements.in pin 1.66.0; requirements.txt pin 1.66.0)` |

It runs in milliseconds, so it would fit CI's `dependabot` job, which took 4 to 6 s on #243 and #264, beside `check_coverage.py`, and it would have failed #243 in seconds with the reason, where the `browser` job took 10 minutes to fail. It guards; it moves nothing, so the pair would still be moved by hand at each release. With candidate 2 there's one version, and nothing for it to compare: on the adopted Dockerfile it exits 1 with `no Playwright version found in: Dockerfile FROM tag`, as its last test expects. It stays a spike file, not a CI step.

## Recommendation

**Candidate 2.** It removes the duplicated version instead of coordinating it: the pip package is the only place Playwright's version lives, so whichever PR moves it moves the browser too, by construction, and `test.sh` passes with it on arm64. It needs no Dependabot feature that can't be tried here, no cooldown exception, and no second workflow. The costs: a build that fetches its browser and Debian packages each time, without a digest, and Debian in place of Ubuntu; the image shrinks to about a third.

Candidate 1 isn't recommended: it can't be tried without a scratch repository, and by #243's timeline it would have produced the same mismatch. Candidate 3 isn't needed with candidate 2. It stays here as the guard to add if candidate 1 is chosen after a scratch-repository trial, or if the Playwright image is kept with the pair moved by hand.

## Adopted (2026-12-22)

ADR 0016's revision takes candidate 2, on the other Python tools' base:
- `tools/browser/Dockerfile` is `plain-python.Dockerfile` on `python:3.15-slim-trixie`, by the digest `tools/conformance`, `tools/contracts` and `tools/migrate` use (`b70a7fb3`), with their `pip install --root-user-action=ignore`.
- `requirements.txt` is recompiled with Python 3.15 (pip-compile 7.7.0, in that image), with the command in its header: only the header's Python changed, since every pin stays and pip-compile lists each pin's files' hashes for every Python. `requirements.in`'s comment no longer asks for a match with the `FROM` line.
- `dependabot.yml`, CI's `browser` job and `test.sh` are unchanged: `/tools/browser` stays in the docker entry (now the Python base) and the pip entry (now Playwright's only version), and `test.sh` builds the image as before.
- `tools/browser/test.sh` on the adopted image, from an empty stack: 27, 1 and 7 passed, every check between and after them, 5 gateway refreshes and none refused, exit 0, in 720 s. The image is 1.42 GB on disk, 377 MB compressed; Python 3.15.3 launches Chrome 161.0.8219.4 (`chromium_headless_shell-1260`).

## Run

From the repository root, with Docker (the commands as run, 2026-12-22):

```sh
# Candidate 3: the check, and its tests
python3 spikes/playwright-pairing/check_pairing.py                       # main on the Playwright image: exit 0
git fetch origin pull/243/head:refs/remotes/origin/pr-243
mkdir -p "$TMPDIR/pr243" && git archive origin/pr-243 tools/browser | tar -x -C "$TMPDIR/pr243"
python3 spikes/playwright-pairing/check_pairing.py --root "$TMPDIR/pr243"  # #243: exit 1
python3 -m unittest discover -s spikes/playwright-pairing -p 'test_*.py'

# Candidate 2: cold builds in a builder of their own, then the image, then the browser test
docker buildx create --name pwpair-cold --driver docker-container --driver-opt image=moby/buildkit:buildx-stable-1 --bootstrap
for f in tools/browser/Dockerfile spikes/playwright-pairing/plain-python.Dockerfile; do
  docker buildx prune --builder pwpair-cold -af
  time docker buildx build --builder pwpair-cold --progress=plain --output type=cacheonly -f "$f" tools/browser
done
docker buildx rm pwpair-cold
docker build -t pwpair-current tools/browser
docker build -t pwpair-plain -f spikes/playwright-pairing/plain-python.Dockerfile tools/browser
docker image ls --tree pwpair-current; docker image ls --tree pwpair-plain
mkdir -p "$TMPDIR/tree" && git archive HEAD | tar -x -C "$TMPDIR/tree"
cp spikes/playwright-pairing/plain-python.Dockerfile "$TMPDIR/tree/tools/browser/Dockerfile"
"$TMPDIR/tree/tools/browser/test.sh"
sed 's#^FROM python:3.12-slim-trixie@sha256:[0-9a-f]*#FROM python:3.15-slim-trixie@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d#; s#python3.12#python3.15#g' \
  spikes/playwright-pairing/plain-python.Dockerfile > "$TMPDIR/py315.Dockerfile"
docker build -t pwpair-py315 -f "$TMPDIR/py315.Dockerfile" tools/browser

# Candidate 1: the config against the schemas (in a container)
docker run --rm -v "$PWD/spikes/playwright-pairing/dependabot.multi-ecosystem.yml:/w/c.yml:ro" python:3.12-slim \
  sh -c 'pip install -q check-jsonschema && check-jsonschema --builtin-schema vendor.dependabot /w/c.yml'
```

## Not tested

- **Candidate 1 on GitHub:** whether Dependabot accepts the copy's config, joins docker and pip in one PR, and how cooldown, `ignore` and each ecosystem's `groups` behave inside the group. That needs a scratch repository.
- **The Dependabot CLI:** its updater and proxy images are amd64-only, and this host is arm64 without emulation. Where it runs, it shows one ecosystem per job, not the combined PR.
- **Candidate 2 on GitHub's runner:** the times above are this host's; the `browser` job's own time with the new image is seen on its first PR.
