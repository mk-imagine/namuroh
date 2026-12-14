# deploy

What production runs from: the deployer, production's compose file, and the public key that verifies each release's signature (ADR 0011). Layout: ADR 0012.

| Path | What |
|---|---|
| `cosign.pub` | The release key's public half. The VM gets the same file |
| `deployer/deployer.sh` | The deployer: deploys the newest signed release record, whole and in order |
| `deployer/plan.py` | Its reading of a record: the images it lists, and the allowlist for its compose file |
| `deployer/namuroh-deployer.service`, `.timer` | systemd: a run every five minutes, and one after boot |
| `deployer/test.sh` | The deployer against real signed records in a throwaway registry |
| `deployer/check-release.sh` | Production's compose file passes the allowlist, and every secret it names is one Vault's policy allows |
| `release/compose.yaml` | Production's compose file, carried in each release record (#92) |

## The deployer

A script of our own, run by a systemd timer, as root (ADR 0011, ADR 0013). Nothing runs between deploys. Each run reads `namuroh-release:main`; if that record isn't running yet, it deploys it:

1. **Verifies** the record's signature, then every image it lists: signed by `cosign.pub`, from `main`.
2. **Renders** the record's compose file in a sandbox: a container with no network that sees only the record, so `env_file`, `include` and `extends` read nothing from the VM, and interpolation sees only the images, `SECRETS_DIR` and the settings file. Every later step uses that rendered file, never the record's own.
3. **Checks it against the allowlist** (`plan.py check`): ordinary container settings only. Refused, among others: privileged mode, added capabilities, devices, host folders, the host's network or process namespaces, an image the record doesn't list, a secret outside `SECRETS_DIR` or named `deployer-…`, and any setting not on its lists.
4. **Writes each secret a service names,** read from Vault, to `SECRETS_DIR`: a root-only folder (0700) in memory, each file readable (0444) so a container's own user can read what's mounted into it, at `/run/secrets/<name>` (ADR 0013).
5. **Refuses to go on if any container can reach the metadata endpoint,** a bare TCP connect from a container on each of the project's networks (ADR 0013's firewall rule).
6. **Holds Keycloak back** if the record's Keycloak version differs from the one its schema records (`migrate keycloak-version`): Keycloak and `keycloak-config` stay as they run, until #94's schema backup exists (ADR 0011). A rebuild at the same version deploys.
7. **Deploys in order:** the migrations; Keycloak's owner run and Keycloak, when Keycloak changed; its realm (`keycloak-config`); any other `deploy` step; then each other service, in dependency order, one at a time, each stopped before its new version starts (ADR 0010); then removes services the record dropped.

A failure stops the run where it is, and the next run tries again. Migrations aren't undone (ADR 0003).

```sh
deployer.sh                 # deploy namuroh-release:main, if it isn't running
deployer.sh deploy REF      # deploy that record (a tag or @sha256:...), verified like any other
deployer.sh rollback        # redeploy the record before the current one (#93)
```

**After a rollback,** the timer holds there while `main` is still the release rolled back from, and deploys the next newer one.

**Its state** is in `STATE_DIR`: `current`, `previous`, and each one's rendered files under `records/`.

### Settings

`/etc/namuroh/deployer.env` (or `DEPLOYER_ENV`), written by the VM's setup script (#126):

| Setting | What |
|---|---|
| `REGISTRY` | `ghcr.io/mk-imagine` |
| `PUBLIC_KEY` | `cosign.pub`'s path on the VM |
| `STATE_DIR` | Where it keeps what it runs, such as `/var/lib/namuroh-deployer` |
| `SECRETS_DIR` | The in-memory folder for secrets, such as `/run/namuroh/secrets` |
| `SETTINGS_FILE` | Production's settings for its compose file, `NAME=value` lines (Docker's `--env-file` format), such as the database's connection string and the site's names. No secrets: they go in Vault |
| `SECRET_SOURCE` | `vault`; or `dir:PATH`, a folder of files (tests) |
| `VAULT_ID`, `OCI_REGION` | The vault's OCID, and the region if the CLI needs it (`vault` only) |
| `REGISTRY_USER` | The account for the registry's sign-in; its token is the Vault secret `deployer-registry-token`, which no container ever gets. Unset: no sign-in (tests) |
| `PROJECT` | The Compose project, `namuroh` by default |
| `METADATA_HOST`, `METADATA_PORT` | The endpoint no container may reach: `169.254.169.254`, `80` |
| `RUN_DIR` | Where each run's scratch space goes, `/run` by default: the registry sign-in stays in memory |

The images it uses itself are pinned by digest in `deployer.sh`: Docker's CLI with Compose (the sandbox), busybox (the metadata check), and Oracle's CLI (Vault, on the host's network, which the firewall rule leaves alone). Dependabot doesn't read those pins, so they're updated by hand.

### Tests

```sh
python3 -m unittest discover -s deploy/deployer -p 'test_*.py'   # the allowlist and the record's images
deploy/deployer/test.sh                                          # 34 checks
```

`test.sh` runs the real `deployer.sh` against real release records (`tools/release/record.sh`), signed with throwaway keys, in a throwaway registry, with stand-in images that log each step they're asked to do. It checks:
- **A first deploy:** it runs in order, the secret arrives as a file, and the next run finds nothing to do.
- **A changed service:** only that service restarts.
- **Rollback,** and the timer holding after it.
- **Keycloak:** an upgrade is held back, and a same-version rebuild is deployed.
- **Refusals,** each leaving everything as it was: a record signed with another key, privileged mode, and a reachable metadata endpoint.

`check-release.sh` renders `release/compose.yaml` in the deployer's sandbox, with made-up digests and settings, and runs the allowlist on it. It also checks that every secret it names is in `infra/variables.tf`'s `vm_secret_names`, which the VM's policy allows. It prints the plan.

CI's `deployer` job runs all three on PRs that touch `deploy/`, `tools/release/` or `infra/variables.tf`.

## Production's compose file

`release/compose.yaml` is the local stack's platform, in production's form:
- **No local-only pieces:** no database container (production's is Autonomous Database), and no local CA (Caddy gets Let's Encrypt certificates).
- **Images only by the record's digests:** nothing is built.
- **Built into images, not mounted:** the migrations, in the migration runner's image, and production's realm, in keycloak-config's (`services/keycloak/realm/production/`).
- **Restarts:** each long-running service restarts after a reboot on its own (`restart: unless-stopped`).

**Its settings file** (`SETTINGS_FILE`) gives three values:

```sh
SITE_HOST=namuroh.com
AUTH_HOST=auth.namuroh.com
DB_DSN=(description=...)   # the Autonomous Database's TLS descriptor
```

**Its secrets,** by Vault's names (`infra/variables.tf`, `vm_secret_names`), each read by the deployer at deploy time. Values go in through the console, where Vault can generate those that only machines use (ADR 0013).

| Secret | Who gets it |
|---|---|
| `db-admin` | The migrations, as ADMIN. It already exists: the database was created with it |
| `db-svc-whoami-owner`, `db-svc-keycloak-owner` | The migrations, which create each schema's owner with it; and Keycloak's owner run |
| `db-svc-whoami-runtime`, `db-svc-keycloak-runtime` | The migrations, which create each runtime user with it; whoami and Keycloak |
| `keycloak-bootstrap-admin` | Keycloak's owner run, which creates that admin the first time; keycloak-config, which signs in with it |
| `keycloak-client-gateway` | keycloak-config, which sets the gateway client's secret; the gateway |
| `redis-gateway` | Redis and the gateway |
| `deployer-registry-token` | The deployer alone: a classic GitHub token with `read:packages` only (ADR 0011). No container gets it |
