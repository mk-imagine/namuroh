# release

Releasing images (ADR 0011, #91). After a push to `main`, `.github/workflows/release.yaml` builds each changed image for arm64, pushes it to `ghcr.io/mk-imagine/namuroh-<name>`, signs its digest with cosign, and verifies the signature as the VM will. **A release is a digest**; the tags `sha-<commit>` and `main` are labels for people.

The run ends with a **release record** (#92): `ghcr.io/mk-imagine/namuroh-release`, one small signed image holding `release.json` (the commit, a digest for every image, and the version of the deployer's files), production's compose file from `deploy/release/`, and the deployer's own files in `deployer/`, as `deploy/deployer/files.txt` lists them (#233), which the deployer installs (`deploy/README.md`, "The deployer's own files"). It's tagged `main` only once it verifies, and the deployer polls that tag, so production gets whole releases, in order. If any image's job fails, no record is published.

**What a push releases:** each image changed since the **last record's commit**, not since the push's own "before". GitHub keeps only the newest run waiting behind a running one, and cancels the rest, so a cancelled run's changes, or a failed run's, are released by the next. A manual run, or a last record that's missing or doesn't verify (say, after a key rotation), releases every image.

| File | What |
|---|---|
| `images.json` | Each released image: its build context, its Dockerfile's target if not the last stage (`app-render` is the app's `render` target), any named build contexts, and the paths whose changes rebuild it. **Its paths are exactly the files its build reads** (#234), each a file or a folder ending in `/`: the Dockerfile, its `.dockerignore`, and what the stages its target needs copy from the context or a named context, less what `.dockerignore` leaves out. So a README, or a test the build doesn't copy, rebuilds nothing and restarts nothing in production; Keycloak's realm files and tests don't restart Keycloak, whose image is its `Dockerfile`, `owner-run.sh` and `file-env.sh`. `test_changed.py` checks every entry against its Dockerfile. Images from one context are always released together |
| `changed.py` | Which images changed since the last record's commit, and whether a record is due: every image when there's no usable last commit. A change to `images.json` releases only the images whose own entry changed: a new one, one built differently (its context, target or named contexts), or one with a path its old paths didn't hold. Narrower paths alone release nothing: the old ones already covered every file the build reads. A record also when `images.json`, the compose file, or one of the deployer's files `deploy/deployer/files.txt` lists, changed |
| `last-record.sh` | The last record, verified, and the commit it recorded; or none, with a warning |
| `record.py` | Writes `release.json`: this run's digests, and the previous record's for every image the run didn't release. Refuses an image `images.json` doesn't list, a reference outside the registry, and a record missing an image |
| `record.sh` | Publishes the record: verifies each released image for this commit, packs the deployer's files, pushes the record as `sha-<commit>`, signs and verifies it, then tags it `main` |
| `deployer-files.sh` | Packs the deployer's files into the record's `deployer/`, with `files.sha256`, and checks such a folder; their version is `files.sha256`'s SHA-256. Refuses a key, a path outside `deploy/deployer/` and `tools/release/`, and what only `send-deployer.sh` installs. The deployer runs it before it installs a record's files |
| `sign.sh` | Signs one digest with the private key, recording `commit=<sha>` and `ref=refs/heads/main` as annotations; the empty `signing-config.json` keeps signatures off Sigstore's public log |
| `check-key.sh` | Run first, before anything is built or pushed: the private key must decrypt with its password and be the private half of `deploy/cosign.pub`, or the run stops in seconds |
| `verify.sh` | Exit 0 only for a digest signed by the given public key with `ref=refs/heads/main`, and the given commit if one is passed. The deployer (#92) uses it before every deploy |
| `cosign.sh` | cosign 3.1.6, pinned by digest, run in Docker as whoever owns the caller's files, with the caller's registry credentials read-only |
| `crane.sh` | crane, pinned by digest, run the same way: resolves tags to digests, and writes and reads the record's one layer |
| `test.sh` | The scripts against a throwaway registry and throwaway keys, on a Docker network with no internet |

## Adding an image

1. Add its entry to `images.json`, and its service to both compose files. Its paths are the files its build reads: `test_changed.py` lists any that are missing or extra. The new entry releases that image alone (`changed.py`).
2. **After its first release, make its package private.** A package that the release workflow creates takes the repository's visibility, and the repository is public, so a new image starts out public. The existing images are private, and production pulls them all with its `read:packages` token. On GitHub: the owner's **Packages**, then `namuroh-<name>`, then **Package settings**, then **Change visibility**, then **Private**. `namuroh-app-render` started out public on 2026-12-18 and was made private the same day, though GitHub's documentation warns that a public package can't be made private again. Until it's done, anyone can pull the image, which holds no secret and nothing the repository doesn't. A deploy doesn't wait for it: production's token reads the package either way.

## Setting it up, on the Mac (once)

The private key never touches namurim or the repository (ADR 0001, ADR 0011).

1. **Make the key pair** in cosign's container, outside the repository, with a long random password from KeePassXC. Read the password once and use those same bytes at every step. A password pasted again can differ by an invisible character; the key then doesn't decrypt, and every release fails at signing with `decryption failed` (2026-12-14). In zsh:
   ```sh
   mkdir -p ~/cosign-release && cd ~/cosign-release
   read -rs "P?Password from KeePassXC: "; echo; export COSIGN_PASSWORD="$P"
   docker run --rm -e COSIGN_PASSWORD -v "$PWD:/k" -w /k ghcr.io/sigstore/cosign/cosign:v3.1.6 generate-key-pair
   docker run --rm -e COSIGN_PASSWORD -v "$PWD:/k" -w /k ghcr.io/sigstore/cosign/cosign:v3.1.6 public-key --key cosign.key | diff - cosign.pub && echo MATCH
   ```
   Go on only after `MATCH`, which shows that the password decrypts the key.
2. **Create the environment `release`** (Settings → Environments), with **Deployment branches: selected branches, `main` only**, before it holds anything.
3. **Add the two environment secrets** from the same shell, then delete the private key. KeePassXC keeps the password:
   ```sh
   gh secret set COSIGN_PRIVATE_KEY --env release --repo mk-imagine/namuroh < cosign.key
   printf '%s' "$COSIGN_PASSWORD" | gh secret set COSIGN_PASSWORD --env release --repo mk-imagine/namuroh
   rm cosign.key; unset P COSIGN_PASSWORD
   ```
4. **Commit `cosign.pub` as `deploy/cosign.pub`,** through a PR. The VM gets the same file.
5. **Set the repository variable `RELEASE_ENABLED` to `true`** (Settings → Variables). The next push to `main` releases what it changed; a manual run (Actions → Release → Run workflow) releases every image.

## Tests

```sh
tools/release/test.sh                                         # sign, verify and records, 41 checks
python3 -m unittest discover -s tools/release -p 'test_*.py'  # which images a push releases; each image's paths; records (needs git)
```

`test.sh` (41 checks) checks that a release signed for `main` and a commit verifies, and that verification refuses another commit, another key, an unsigned image, a signature recording another branch, and a tag in place of a digest; a wrong password can't sign; and `check-key.sh` passes the right key and password for its public key, and refuses a wrong password, a trailing newline, and another key's public key. For release records: the first needs every image; a later one keeps the previous digest of each image it didn't release; an unsigned image, one signed for another commit, or a missing one publishes nothing and leaves `main` where it was; and `last-record.sh` finds the last record's commit, or none for a record that doesn't verify. Every record carries the deployer's files exactly as `files.txt` lists them, matching `files.sha256`, whose version `release.json` names (#233); a list naming a key, the deployer's own unit or `launch.sh`, a path outside the deployer's folders, or leaving out `deployer.sh` publishes nothing; and `deployer-files.sh check` refuses an altered file, an unlisted one and a missing one. cosign runs with no route to the internet, so signing can't reach the public log. `SHOW_REASONS=1` prints why each refusal happened. `test_changed.py` also reads each Dockerfile, the stages its released target needs, and what they copy, and checks that the image's paths cover exactly those files: none missing, none extra (#234). Its reader refuses what it doesn't model, such as heredocs and bind mounts, rather than count too few. `test_workflow.py` checks that the release workflow names `bash` for its steps, which adds pipefail: without it, a record the registry refused left the run green. CI's `release-tools` job runs them all on PRs that touch `tools/release/` or `deploy/deployer/`, and its `image-paths` job runs `test_changed.py` on every PR, since a Dockerfile's edit, or a new file in a build context, can change what a build reads.

## Not yet

- **The VM's side** (#92): the public key, a `read:packages` token, and `verify.sh` before each deploy.
- **The migrations and production's realm file** travel with a release once the deployer decides how (#92).
- **Runbooks:** rotating the signing key and the VM's token (ADR 0011, Open).
