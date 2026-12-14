# release

Releasing images (ADR 0011, #91). After a push to `main`, `.github/workflows/release.yaml` builds each changed image for arm64, pushes it to `ghcr.io/mk-imagine/namuroh-<name>`, signs its digest with cosign, and verifies the signature as the VM will. **A release is a digest**; the tags `sha-<commit>` and `main` are labels for people.

| File | What |
|---|---|
| `images.json` | Each released image: its build context, any named build contexts, and the paths whose changes rebuild it |
| `changed.py` | Which images a push changed: every image when there's no usable previous commit (a first push, a manual run) or `images.json` itself changed |
| `sign.sh` | Signs one digest with the private key, recording `commit=<sha>` and `ref=refs/heads/main` as annotations; the empty `signing-config.json` keeps signatures off Sigstore's public log |
| `check-key.sh` | Run first, before anything is built or pushed: the private key must decrypt with its password and be the private half of `deploy/cosign.pub`, or the run stops in seconds |
| `verify.sh` | Exit 0 only for a digest signed by the given public key with `ref=refs/heads/main`, and the given commit if one is passed. The deployer (#92) uses it before every deploy |
| `cosign.sh` | cosign 3.1.6, pinned by digest, run in Docker as whoever owns the caller's files, with the caller's registry credentials read-only |
| `test.sh` | The scripts against a throwaway registry and throwaway keys, on a Docker network with no internet |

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
tools/release/test.sh                                         # sign and verify, 12 checks
python3 -m unittest discover -s tools/release -p 'test_*.py'  # which images a push releases
```

`test.sh` (16 checks) checks that a release signed for `main` and a commit verifies, and that verification refuses another commit, another key, an unsigned image, a signature recording another branch, and a tag in place of a digest; a wrong password can't sign; and `check-key.sh` passes the right key and password for its public key, and refuses a wrong password, a trailing newline, and another key's public key. cosign runs with no route to the internet, so signing can't reach the public log. `SHOW_REASONS=1` prints why each refusal happened. CI's `release-tools` job runs both on PRs that touch `tools/release/`.

## Not yet

- **The VM's side** (#92): the public key, a `read:packages` token, and `verify.sh` before each deploy.
- **The migrations and production's realm file** travel with a release once the deployer decides how (#92).
- **Runbooks:** rotating the signing key and the VM's token (ADR 0011, Open).
