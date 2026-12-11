# S2 — Keycloak on Oracle (spike, throwaway)

> **Archived.** This spike's code is under the tag `archive/spike-s2` (`git checkout archive/spike-s2`), and isn't reused in v2. The Run steps below need that checkout.

See `docs/PHASE_0_SPIKES.md`, S2. Not carried into Phase 1. Builds on S1: same database targets, same migration runner.

**Status (2026-12-10):** steps 1–7 pass locally, and step 8 (steps 2–6 against namuroh-dev, from namurim) passes.

## Run (local target)

```sh
python3 -c 'import secrets;[print(f"{k}=Pw{secrets.token_hex(10)}") for k in ("ADMIN_PASSWORD","SVC_KEYCLOAK_PASSWORD","SVC_KEYCLOAK_APP_PASSWORD","KC_ADMIN_PASSWORD","S2_TEST_PASSWORD","S2_GATEWAY_SECRET","S2_CHECK_SECRET")]' > .env
docker compose up -d --wait db
docker compose run --rm --build migrate
docker compose up -d --build --wait keycloak      # first start: ~50 s, it creates its schema
docker compose run --rm --build check all         # db, realm, claims, account, metrics
docker compose restart keycloak && docker compose up -d --wait keycloak
docker compose run --rm check restart
docker compose stop keycloak && docker compose run --rm export && docker compose start keycloak
./ladder.sh 200x10 200x25 200x50 200x100 400x25 4000x25 5000x25 10000x25
```

**Measurement options:**
- `KC_MEM_LIMIT=2000m` changes the limit, and `KC_JAVA_OPTS_APPEND=-XX:NativeMemoryTracking=summary` turns on native memory tracking.
- Add `compose.heap.yaml` for the heap cap, or `compose.runtime-user.yaml` for the runtime user, with `-f compose.yaml -f <file>` or `COMPOSE_FILE`.

**Don't change `ADMIN_PASSWORD` in `.env` while the stack exists.** It is the database container's `ORACLE_PASSWORD`, so compose recreates that container, and this image keeps its database inside the container, not in a volume.

## Layout

- `keycloak/Dockerfile`:
  - `quay.io/keycloak/keycloak:26.8.2`, pinned by index digest, plus `ojdbc17` and `orai18n` 23.26.2.0.0, the version Keycloak's database guide names. Both are fetched with `ADD --checksum`, matching Maven Central's published SHA-256. `orai18n` is under `com.oracle.database.nls`, not `jdbc`.
  - Build options: `db=oracle`, `cache=local` (one instance, no clustering, no `jdbc-ping` table), health and metrics.
- `compose.yaml`: its own Oracle Free database on host port 1522, beside S1's.
  - Keycloak runs `start --optimized --import-realm` with `mem_limit` 1400m.
  - Its pool is 1/1/5 (initial, min, max), and its JDBC URL is S1's connect descriptor behind `jdbc:oracle:thin:@`.
  - The `migrate` and `check` services reuse S1's runner image (python-oracledb).
- `migrations/_admin/004_keycloak_user.sql`: `svc_keycloak`, with S1's owner privileges (CREATE SESSION, TABLE, SEQUENCE, VIEW and a quota). That is enough for Keycloak to create its 101 tables. It is numbered 004 because the runner keys applied files by name, and namuroh-dev's ADMIN history already holds S1's 001–003, so every service's admin files share one numbering, which ADR 0003 should say.
- `migrations/_admin/005_keycloak_runtime_user.sql` and `migrations/svc_keycloak/001_runtime_grants.sql`: `svc_keycloak_app` (open question 2), with S1's schema privileges, granted by the owner.
- `realm/namuroh.json`, the realm as code:
  - Clients: `gateway` (confidential, standard flow, PKCE S256, for S3) and `s2-check` (direct grants, for the checks only; it never goes in a real environment's realm file).
  - Groups: `svc-a`, `svc-b` and `svc-c`.
  - The user profile declares `namuroh_uid` as admin-only.
  - The test user is in `svc-a` and `svc-b` and has the role `default-roles-namuroh`.
  - The `namuroh_uid` and `groups` mappers sit on each client. A `clientScopes` list in an import file may replace Keycloak's built-in scopes, so the file doesn't define one.
  - Secrets come from `${…}` placeholders.
- `check/check.py`: the checks, plus `burst N C` (N password sign-ins, C at a time; it polls `v$session` and the heap).
- `ladder.sh`: bursts in steps. Each step records the container's peak memory, sampled from its cgroup, and then the heap still in use after a forced full GC (`jcmd GC.run`).
- `out/` (gitignored): the export, the ladder logs, a refresh token. **The export holds client secrets and password hashes.**
- `uid-retry/` and `compose.uid-retry.yaml`, an add-on, **not adopted**: a Keycloak plugin that checks a new user's random ID before the insert and draws another if it is taken. `uid-retry/collide.sh` forces collisions and runs the usual checks. See "Colliding user IDs" below.

## Results, local (2026-12-10, Mac arm64, OrbStack with 10 CPUs, `gvenzl/oracle-free:23.26.4-slim-faststart`)

| Step | Result |
|---|---|
| 1. Image | Builds on arm64; 660 MB |
| 2. Character set | AL32UTF8 / AL16UTF16: pass |
| 2. First start | About 50 s to ready (47, 52 and 51 s in three runs): about 36 s for Liquibase to create the schema, 3 s for the realm import. The log says "started in 3.4s" before any of that, so readiness is HTTP 200 from `/health/ready`, not that line |
| 2. Restart | 8 s to ready |
| 2. Schema | 101 tables. 10.4 MiB empty, 75.9 MiB with about 20,000 sessions persisted (about 3.3 KB each) |
| 2. Database sessions | 3–5 when idle (the pool keeps what it opened); never above 5 (the pool cap), even with 100 sign-ins at once |
| 3. Realm import | Realm, both clients, groups and user, all from the file: pass |
| 4. Groups | Tokens list `svc-a` and `svc-b` only: pass |
| 5. Claims | Access and ID tokens carry `namuroh_uid` and `groups`; `iss` is `http://localhost:8080/realms/namuroh`: pass |
| 5. Read-only `namuroh_uid` | The user's own change through the account API gets 400 `error-user-attribute-read-only`, and the value is unchanged: pass |
| 6. Restart | Realm and user intact; the log says "Realm 'namuroh' already exists. Import skipped"; a refresh token from before the restart still works, in the same session: pass |
| 6. Rebuild from scratch | Deleting the database and starting over from the realm file reproduces all of the above: pass |
| 7. Export | 8 s with Keycloak stopped. Contents below |

### What the export holds (step 7)

- **The user:** Keycloak's user ID (a UUID, distinct from `namuroh_uid`), username, email, names, groups as paths (`/svc-a`) and attributes (`namuroh_uid`).
- **The password:** Argon2id version 1.3, 5 iterations, memory 7168 KiB, parallelism 1, a 32-byte hash and a 16-byte salt, both base64. These are standard parameters, so another provider that verifies Argon2id can take the hashes as they are; only the encoding needs converting, for example to a PHC string.
- **Client secrets, in plain text.** So the export is a secret, and so is a backup of the schema (S5).
- **Not included:** events, persisted sessions and revoked tokens, as Keycloak's docs say. Users re-sign in after a move.

### Memory: what it depends on

The question changed from "does 1.4 GB hold?" to "what does Keycloak's memory depend on, and what bounds it?" Passing one test at 1.4 GB would not show that production fits.

| Configuration | Limit | Peak container | Heap retained after full GC: 200 → 10k → 20k sessions | Not tracked by the JVM | Sign-ins/s, 25 at a time |
|---|---|---|---|---|---|
| Image default (heap 70% of the limit) | 1400 MiB | 934 MiB | 138 → 168 → 169 MiB | about 260 MiB | 201 |
| Image default | 2000 MiB | 1074 MiB | 133 → 168 MiB | 258 MiB | 223 |
| `-Xmx512m`, `MALLOC_ARENA_MAX=2` | 1400 MiB | 757 MiB | 141 → 165 MiB | 40 MiB | 204 |

No OOM kills and no failed sign-ins in any run.

- **Sessions are bounded.** The retained heap grows about 3 KB per session up to about 10,000 sessions, then stays flat. In local mode the sessions cache appears capped at about 10,000 entries. (Keycloak's `--cache-embedded-sessions-max-count` options say they apply only to clustered caches, so the cap is inferred from the plateau.)
- **Concurrency costs time, not memory.** At 1400 MiB, with 10, 25, 50 and 100 sign-ins at once, the median was 71, 163, 333 and 627 ms and the p95 110, 267, 650 and 976 ms. Throughput stayed at about 130–150 sign-ins a second, since Argon2 is CPU-bound, and peak heap stayed at 180–210 MiB at every level.
- **The risk is the default heap sizing, at either limit.** Native memory tracking at 2000 MiB counted about 386 MB outside the heap (metaspace 144, symbols 53, code 74, GC 63, class 24, threads 8) and about 260 MiB more outside the JVM's accounting. Together that is about 650 MiB on top of the heap. The image's heap maximum is 70% of the limit, 980 MiB at 1400 and 1400 MiB at 2000, so in both cases heap maximum plus overhead exceeds the limit. The limit only holds while the heap stays small, which it did here; G1 committed only 300–371 MiB. A bigger limit doesn't fix this, because the heap maximum grows with it.
- **The fix is to bound memory in configuration.** With `JAVA_OPTS_KC_HEAP=-Xms256m -Xmx512m` (about 3 times the retained heap at the session cap) and `MALLOC_ARENA_MAX=2`, the untracked memory fell from about 260 MiB to 40 MiB, and throughput and latency were unchanged. The worst case is then about 920 MiB (512 heap + about 370 JVM overhead + about 40 other), about 480 MiB under a 1400 MiB limit, however busy Keycloak gets.

**Not measured, so not yet known for production:**
- Many users: this realm has one, and the users cache has its own cap.
- More clients or realms, stored events, identity brokering.
- (The VM's shape is measured in step 8, below.)

**For ADR 0004:**
- Cap the heap explicitly and set `MALLOC_ARENA_MAX=2`.
- Set the container limit to the heap cap plus about 700 MiB, plus margin.
- Phase 1 watches the retained heap (`jvm_gc_live_data_size_bytes`), anonymous memory against the limit, OOM kills and GC pause time.

### Runtime user (open question 2)

`compose.runtime-user.yaml` signs in as `svc_keycloak_app` (CREATE SESSION only, plus the owner's 23ai schema privileges). It runs with `--db-schema=svc_keycloak` and `--spi-connections-jpa--quarkus--migration-strategy=validate`, on a schema the owner has already created.

- **It works.** `v$session` shows only `SVC_KEYCLOAK_APP`. All checks, a 1,000-sign-in burst and a restart pass, with sessions never above 5.
- **One rough edge.** Keycloak's index checker reports 125 indexes as missing at every start, but all 125 exist. It looks in the session's own schema, since `--db-schema` qualifies table names without switching the session's schema. The warning would hide a real missing index. A fix to try: a logon trigger that sets `CURRENT_SCHEMA` for that user.
- **Upgrades.** Each Keycloak upgrade needs one run as the owner with `migration-strategy=update`. Alternatively, `manual` writes the SQL to a file, which our migration runner could apply, keeping all DDL in one tool (ADR 0003).

### Smaller findings

- **Users imported from a realm file get no default roles.** The first import gave the test user no role mappings, so its token had no `account` audience and the account API returned 401. Listing `"realmRoles": ["default-roles-namuroh"]` fixed it. Any user import, including a future migration, has to grant roles explicitly.
- **My first healthcheck was wrong.** A `DOWN` body from `/health/ready` still contains `"UP"` for sub-checks, so grepping the body passed too early. Now it checks the HTTP status.
- **Liquibase warns 75 times** on a first start that it can't read `DBA_RECYCLEBIN`. It is harmless here. A `select` grant on `sys.dba_recyclebin` for the owner would probably silence it (not tried).
- **An `ORA-17008` warning** appears after an export, from a background index check running after the pool closed. It is harmless.
- **Realm import only creates.** A realm that exists is skipped, so changing clients or groups later needs another route (open question 3, for Phase 1).

## Results, cloud (step 8, 2026-12-10, namuroh-dev from namurim)

namurim is an A1 VM in San Jose with 4 OCPUs, the same shape as production's. It reaches namuroh-dev over TLS without a wallet (JDBC thin with the JDK's trust store, no extra setup), as the agent user in rootless Docker.
- **Setup:** `.env.cloud` was made on namurim: ADMIN, `DATA_TS` and `DB_DSN` came from S1's `.env.cloud`, and S2's passwords were generated there. No secret crossed the network.
- **Run:** with `COMPOSE_FILE=compose.yaml:compose.cloud.yaml COMPOSE_ENV_FILES=.env.cloud`, the same commands as locally.
- **Afterward:** the stack was stopped, so only namurim's keep-alive timer connects to namuroh-dev.

| Step | Result |
|---|---|
| Migrations | `_admin/004`, `005` as ADMIN (S1's 001–003 skipped), then `svc_keycloak/001` as the owner: pass |
| Character set | AL32UTF8 / AL16UTF16: pass |
| First start | **106 s** to ready, about 85 s of it creating the schema (about 36 s locally); the same 75 `DBA_RECYCLEBIN` warnings |
| Restart | 12 s to ready, import skipped, the session from before still works: pass |
| Checks | Realm, groups, claims, read-only `namuroh_uid`, restart: all pass; 102 tables (Keycloak's 101 plus the runner's), 10.5 MiB; 4 database sessions when idle |
| Image on namurim | 774 MB |

**Memory and throughput on the VM's shape** (no failed sign-ins, no OOM kills):

| Configuration | Sign-ins at once: median latency | Sign-ins/s | Peak container | Heap retained after full GC (200 → 10.8k sessions) |
|---|---|---|---|---|
| Image default, 1400 MiB | 10: 316 ms; 25: 449–610 ms; 50: 1281 ms; 100: 2127 ms | 31–56 | 744 MiB | 97 → 121 MiB |
| `-Xmx512m`, `MALLOC_ARENA_MAX=2`, 1400 MiB | 25: 486 ms; 100: 2700 ms | 34–51 | 687 MiB | 96 → 113 MiB |

- **Throughput is CPU-bound** (Argon2), not limited by the 5-connection pool: during the 6,000-sign-in step Keycloak used about 360% of 400% CPU, and sessions never went above 5.
  - At about 50 sign-ins a second, a burst of 100 users signing in at once waits about 2–3 s.
  - If that ever matters, the levers are more CPU or cheaper Argon2 parameters, not more connections.
- **Memory is a little lower than on the Mac**, with fewer CPUs and so fewer threads. With the heap cap, the JVM's native memory tracking committed 629 MB (256 of it heap), and the untracked rest was about 30 MiB. So the bounded worst case is about 915 MiB, the same as the Mac's.

## Colliding user IDs (add-on, 2026-12-10, local): not adopted

**The question:** `namuroh_uid` is Keycloak's user ID (plan, decisions table), a random version 4 UUID. If a new user's ID is already taken, can sign-up retry with a fresh one instead of failing?

**Decision (Mark, 2026-12-10): no retry; Phase 1 runs stock Keycloak.**
- A collision is far too unlikely to matter. Even odds come only at about 2.7 × 10¹⁸ users, and with a million users the chance is about 1 in 10²⁵.
- Today's failure is already safe, as the first case below shows. The primary key refuses the duplicate, the request rolls back, and the existing user is untouched. Trying again draws a new ID.
- The realistic cause of repeated IDs is a broken random number generator, such as a cloned VM, not chance. The primary key covers that too, and a retry would only hide it for a few attempts.
- The plugin would cost Java code on an interface Keycloak calls internal, checked on every upgrade.
- If we build our own sign-in provider, it retries in its own code: catch ORA-00001 and draw again. We control its transactions, so that needs no internal interface.

**The misleading message stays.** Only the admin API shows "User exists with same username or email" (409). That string is fixed in Keycloak's Java (`UsersResource`), and no setting or theme changes it, so changing it only for collisions would take the same plugin. Self-registration and sign-in through an outside provider don't catch the error (`RegistrationUserCreation`, `IdpCreateUserIfUniqueAuthenticator`). The person sees Keycloak's generic error page, and trying again works.

**What Keycloak 26.8.2 does today** (from its source):
- `JpaUserProvider.addUser` draws `UUID.randomUUID()` and inserts it with no check.
- A taken ID fails on `USER_ENTITY`'s primary key, and Keycloak converts that into its generic duplicate error. The whole request rolls back, so nothing attaches to the existing user.
- The admin API then answers 409 "User exists with same username or email", which is misleading. Sign-up pages show an error.
- A retry after the failed insert is impossible: the failure marks the request's transaction for rollback.

**The plugin tested** (`uid-retry/src`, about 60 lines of Java):
- `NamurohUserProvider` extends Keycloak's `JpaUserProvider` and changes only how a new user's ID is drawn. It looks the ID up first (`em.find`, one primary-key read per new user), and draws again if it's taken, up to `max-attempts` (default 5). Then it fails with a message pointing at the random number generator.
- An explicit ID, from a realm import for example, passes through unchanged.
- It is selected at build time with `--spi-user--provider=namuroh`. Keycloak finds its user provider by the configured default, not by name.
- Every way of creating a user ends in `session.users().addUser(realm, username)`, so every way goes through the plugin:
  - the admin API and self-registration, through the user profile (`DeclarativeUserProfileProvider`);
  - sign-in through an outside provider (`IdpCreateUserIfUniqueAuthenticator`).
- It compiles in Docker against the jars the server ships (`uid-retry/Dockerfile`), so a changed internal API fails the image build rather than a sign-up.

**Results** (`uid-retry/collide.sh`): alice's existing ID is handed out first, through the spike-only `test-first-ids` setting.

| Case | Attempts | Forced collisions | Result |
|---|---|---|---|
| Keycloak's behavior (check off) | 0 | 1 | 409 "User exists with same username or email"; no user created |
| Retry | 5 | 2 | 201, on the third draw, with a fresh ID. A warning is logged per taken ID. The new user signs in with `sub` = the new ID |
| Exhausted | 3 | 3 | 400 "Could not create user"; the log says "No unused user ID after 3 attempts; is the random number generator broken?" |

- In every case alice's row and credentials are unchanged, and alice still signs in with `sub` = alice's ID.
- With the plugin at its defaults, `check.py all` passes.

**Costs and limits:**
- Keycloak warns at build: "KC-SERVICES0047: namuroh … is implementing the internal SPI user. This SPI is internal and may change without notice". The plugin depends on `JpaUserProvider`'s constructor, its `em` field and its two `addUser` methods. Rerun `collide.sh` on every Keycloak upgrade.
- Two sign-ups drawing the same new ID at the same moment both pass the check. The primary key then refuses the second, which fails cleanly as it does today.
- Odds, for scale: with a million users, the chance of any collision at all is about 1 in 10²⁵.

## Not yet done

- Open question 3, changes to a realm after its first start: Phase 1.
- ADR 0004, with the sizing above.
