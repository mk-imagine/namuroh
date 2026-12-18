# keycloak

The sign-in provider (ADR 0004): Keycloak's stock image, pinned by digest, plus Oracle's JDBC driver. No custom code. Its tokens carry ADR 0005's claims.

## Files

- `Dockerfile`: the image. The driver version is the one Keycloak names in its own `pom.xml` (`oracle-jdbc.version`), and the jars are pinned by SHA-256.
- `owner-run.sh`: the owner run, a deploy step (below).
- `file-env.sh`: the image's start script. Secrets arrive as files (ADR 0013), and Keycloak reads only environment variables, so it reads each `<NAME>_FILE` that points into `/run/secrets/` into `<NAME>`, then starts Keycloak, or the owner run. Only `/run/secrets/` counts: Keycloak's own options ending in `_FILE`, such as `KC_HTTPS_CERTIFICATE_FILE`, pass through untouched. keycloak-config-cli's image uses it too.
- `realm/local/namuroh.json`: the local stack's realm, applied by keycloak-config-cli (`services/keycloak-config/`), with `$(env:NAME)` placeholders. The local stack mounts it.
- `realm/production/namuroh.json`: production's realm, the local one minus its test users and the `local-check` client. keycloak-config's image carries it (#92), since production mounts no host folders. `realm_drift.py` (CI's `keycloak` job) fails if the two differ in anything else, so a change goes in both.
- `realm/local/master.json`, `realm/production/master.json`: the master realm's settings, and only those named (#141): brute-force protection, and `frontendUrl`, the admin console's address (below). The two are the same, and `realm_drift.py` fails if they differ.
- `test.sh`, `check.py`, `realm_check.py`, `lockout_check.py`: the checks below.

Its database users are in `migrations/_admin/` (`007`–`011`), and the runtime user's grants in `migrations/svc_keycloak/`.

## How it runs

1. **The migrations** create `svc_keycloak` (the owner) and `svc_keycloak_app` (the runtime user), both on profile `svc_keycloak`: 5 sessions, passwords that don't expire or lock (ADR 0002, ADR 0010). The owner grants the runtime user read and write on every table in its schema before any table exists; schema privileges cover tables created later.
2. **The owner run** (`keycloak-owner` in `compose.yaml`, profile `deploy`) starts Keycloak as the owner with `migration-strategy=update`. Liquibase creates the schema, or changes it after an upgrade; once `/health/ready` answers 200, the run stops Keycloak. It also creates the first admin, `bootstrap-admin`, since Keycloak does that only at its very first start, and sets the master realm's `frontendUrl` to the admin console's address (below) before keycloak-config signs in: changing it changes the master realm's token issuer, so a sign-in held across the change, keycloak-config's, gets 401 at its next call. The owner's password never reaches the running service.
3. **Keycloak** starts as the runtime user with `migration-strategy=validate`, and holds its 5 sessions, pinned (`KC_DB_POOL_*` all 5).
4. **The realm** (#20): keycloak-config-cli (`services/keycloak-config/`) creates the realm from its file, or changes it to match. Keycloak's own import isn't used, since it skips a realm that exists.

`tools/stack.sh up` runs all four. Browsers reach Keycloak through Caddy (`services/proxy/`), so its issuer is its public name: `https://auth.namuroh.test/realms/namuroh` locally (`KC_HOSTNAME`). Services inside the network may still call `http://keycloak:8080` directly; the admin API is reached only that way.

## The admin console

Caddy passes only the namuroh realm (#141): the admin console, the admin API and the master realm answer 404 through it. The console's address is `http://localhost:8081` (`KC_HOSTNAME_ADMIN`), and so is the master realm's `frontendUrl` (`master.json`), so the console's own sign-in uses it too. Without the `frontendUrl`, the console would sign in through the public `/realms/master/`, which Caddy refuses.

- **Production** publishes Keycloak on the VM's loopback, `127.0.0.1:8081`, reached through an SSH tunnel (`deploy/README.md`, "Keycloak's admin console").
- **The local stack** publishes no port, so stacks in parallel don't collide. To open its console, forward one with Caddy's image, from the stack's network:
  ```sh
  docker run --rm -p 127.0.0.1:8081:8081 --network namuroh_default namuroh-proxy \
    caddy reverse-proxy --from :8081 --to keycloak:8080
  ```
  then open http://localhost:8081/admin/ and sign in as `bootstrap-admin`, its password `KC_BOOTSTRAP_ADMIN_PASSWORD` in `.env`. On namurim, tunnel the port first: `ssh -L 8081:127.0.0.1:8081 namurim`.

## The lockout

The namuroh realm locks an account for a while after repeated failed sign-ins (ADR 0017), on top of Caddy's 20 sign-ins a minute per address, which many addresses get around. The lockout is per account, whatever the address, and **always temporary**: a permanent one would let anyone lock an account, the owner's included, by failing on purpose. The realm file names every setting, so keycloak-config owns them all, and `realm_drift.py` fails if one is missing, if `permanentLockout` isn't `false`, or if the wait can pass 15 minutes.

| Setting | Value | What it does (Keycloak 26.8) |
|---|---|---|
| `bruteForceProtected` | `true` | Turns the lockout on |
| `permanentLockout`, `maxTemporaryLockouts` | `false`, `0` | Never disables the account; every lockout ends by itself |
| `bruteForceStrategy` | `MULTIPLE` | The wait is `waitIncrementSeconds` × (failures ÷ `failureFactor`, rounded down) |
| `failureFactor` | `10` | The first lockout comes at the 10th failure; from then, each further failure locks again |
| `waitIncrementSeconds` | `60` | 1 minute after 10 failures, 2 after 20, and so on |
| `maxFailureWaitSeconds` | `900` | The cap, 15 minutes, reached at 150 failures |
| `maxDeltaTimeSeconds` | `43200` | Failures are forgotten after 12 hours without one; a successful sign-in forgets them at once |
| `quickLoginCheckMilliSeconds`, `minimumQuickLoginWaitSeconds` | `1000`, `60` | Two failures less than a second apart lock for a minute, before the 10th |

What a client sees: the token endpoint answers `400 invalid_grant`, "Invalid user credentials", and the sign-in form "Invalid username or password.", whether the password is wrong or right while the account is locked. Keycloak doesn't check the password while it's locked, nor count the try. Sessions already open, and their refresh tokens, keep working. The master realm has its own lockout, with Keycloak's defaults (`master.json`), so a locked namuroh account never locks the admin console. To unlock an account at once, see `deploy/README.md`, "Unlocking a locked account". Keycloak 26.8 keeps the failures in its database, so a restart doesn't unlock anyone.

**Rotating the realm's signing key** is a runbook in `deploy/README.md` ("Rotating Keycloak's signing key", #40). Keycloak publishes a passive key, so services accept tokens under the old key until it's disabled. The keys aren't in the realm files, and keycloak-config leaves them alone; `test.sh` checks that a key provider added by hand survives a run (#171).

Admin tokens carry the issuer `http://localhost:8081/realms/master` wherever they're asked for, and Keycloak accepts them under any address it answers on, so `check.py`, `realm_check.py`, keycloak-config and the restore drill keep calling `http://keycloak:8080` (or the drill's own container) unchanged.

**Settings that matter:**
- `KC_DB_SCHEMA=SVC_KEYCLOAK`, in capitals, as Oracle stores it. Keycloak's index check passes the name to JDBC as written; in lower case it finds no index and reports every one missing (#21).
- Heap capped at 512 MiB with `MALLOC_ARENA_MAX=2`, under a 1400 MiB container limit (ADR 0004).
- Readiness is HTTP 200 from `/health/ready` on port 9000. A `DOWN` body still holds sub-checks that are `UP`, so the status line decides.

## The local realm

- Groups `whoami`, and `admin`, which the app shows its admin area to (ADR 0018). Production's realm has `admin` too, with no members: people are added to it by hand (ADR 0005).
- The gateway's client, with PKCE and standard token exchange; whoami's audience-only client.
- `local-check`, a direct-grant client for the checks. **Local only:** never in a real environment's realm file (ADR 0004).
- Test users: `alice`, in `whoami`; `carol`, in no group (new users get no groups, ADR 0005); `bob`, in `admin`. Their password, and the clients' secrets, are placeholders filled from `.env`.

## Checks

```sh
services/keycloak/test.sh
```

From an empty database, in its own Compose project: the migrations, the owner run, Keycloak and whoami. Then:
- alice signs in, and her token carries the realm's issuer, whoami's audience, a 5-minute expiry, `groups: ["whoami"]`, and her Keycloak user ID as `namuroh_uid`;
- whoami accepts the token and names her; carol is refused with 403;
- the runtime user holds exactly 5 sessions, the owner none, and a sixth is refused (`ORA-02391`);
- **the realm changes after its first start** (#20): a changed file (a new group, a new display name) applied over the running realm takes effect; the original file then removes the group and restores the name; the gateway's client keeps its internal ID throughout, and alice's refresh token keeps working (`realm_check.py`);
- **a hand edit doesn't outlast the next run** (#171): the realm's `accessTokenLifespan`, which the file names, raised through the admin API, is back to the file's value after keycloak-config applies the same file again; a key provider added by hand, which the file doesn't name, is still there (`realm_check.py`);
- **the lockout** (`lockout_check.py`), with the realm file's own values, straight at Keycloak rather than through Caddy, whose sign-in limit the browser test uses up (#213): the live realm has the file's brute-force settings; after 10 wrong passwords, carol's right one is refused, by the token endpoint and by the form, with a wrong one's answer; a refresh token from before still works; after the first lockout's minute her password works again; locked again, she's still locked after Keycloak restarts; `kcadm.sh` unlocks her, as `deploy/README.md`'s runbook does, and her password works at once. About 140 s;
- after Keycloak stops, the runtime user can't create or drop a table (`ORA-01031`);
- the log reports no missing index.

**Measured** (2026-12-13, arm64, Oracle Free 23.26.4): the owner run takes about 97 s from an empty database, and Keycloak is ready about 16 s later.

## Upgrades

Each Keycloak release comes as its own PR from Dependabot (ADR 0016). On that PR:
- **the driver follows Keycloak:** a workflow moves the driver files to the version the new release names (`tools/keycloak-driver/`), and CI's check refuses a mismatch;
- **CI tests the upgrade itself** (ADR 0004), with `upgrade-test.sh`: the base branch's Keycloak creates the schema and imports its realm, the new Keycloak's owner run upgrades the schema, and the new Keycloak runs `check.py`'s checks. The test reads each phase's version from Keycloak's own startup line, so it fails if the old phase didn't really run the old release. When the image is unchanged, there's nothing to test.

```sh
services/keycloak/upgrade-test.sh origin/main          # the base branch's Keycloak as the old one
OLD_DIR=/path/to/old services/keycloak/upgrade-test.sh  # or an old services/keycloak folder
```

Measured from 26.7.5 (driver 23.26.0) to 26.8.2 (driver 23.26.2), 2026-12-13: the old owner run and realm import took about 100 s, the new owner run's upgrade about 30 s, and every check passed.

## Known warnings

- **`DBA_RECYCLEBIN`, 75 of them, during the owner run only** (#25). Liquibase asks for `SELECT ON SYS.DBA_RECYCLEBIN` so it can fix constraint names when a dropped table is restored from the recycle bin. Nothing here restores tables that way, so the warnings are harmless. The grant can't be made locally: SYSTEM doesn't hold it with grant option (`ORA-01031`).
- **"Unable to check for missing database indexes: Closed connection", during the owner run only** (#142; ADR 0004). Expected and harmless. The index check runs in the background after Keycloak is ready, and the run stops Keycloak under it. The run also turns off the check's creating of missing indexes (`--spi-connections-jpa--quarkus--auto-create-missing-indexes=false`): indexes change only through the migrations or Keycloak's own Liquibase. The runtime Keycloak, with `migration-strategy=validate`, never creates them, and runs the same check in full. That check is the one that counts: in production, the hourly backup check reads Keycloak's log for its warnings and alerts on any (deploy/README.md).
