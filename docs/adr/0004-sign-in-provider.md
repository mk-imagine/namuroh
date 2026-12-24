# ADR 0004: Sign-in provider, its configuration and its exit path

**Status:** Accepted (2026-12-11). Proposed 2026-12-10. **Revised 2026-12-13** (proposed and accepted the same day): built in the local stack (#86): both of Keycloak's users on one profile, how the owner run works, the schema named in capitals (#21), and the recycle-bin warnings documented as harmless (#25). **Revised 2026-12-14** (proposed 2026-12-13): the realm applied by keycloak-config-cli (#20), and the upgrade test built (#72). **Revised 2026-12-15** (proposed and accepted the same day): the master realm's console address set by the owner run (#141). **Revised again 2026-12-15** (proposed and accepted the same day): Keycloak never creates an index itself; the owner run's failed index check is expected, and the runtime Keycloak's check, which alerts, is the one that counts (#142). **Revised 2026-12-16** (proposed and accepted the same day): Keycloak's memory watched and alarmed (#24). **Revised again 2026-12-16** (proposed and accepted the same day): every keycloak-config run applies the whole file, its import cache off (#171). **Revised 2026-12-17** (proposed and accepted the same day): the pre-upgrade backup built (#206). **Revised 2026-12-23** (proposed 2026-12-22, accepted 2026-12-23): the runtime user keeps its schema privileges, the one runtime user that does, though they reach the runner's migration history (#224).
**Spike:** S2. Results in `spikes/s2/README.md`.

## Context

The plan chose Keycloak, storing its data in its own Oracle schema ("Decision: sign-in data lives on Oracle, with Keycloak"). S2 had to show three things:
- that it runs on Oracle within its memory and session budget;
- that the realm can be rebuilt from code;
- that its data can be taken out again.

Its fallback, Rauthy with its data on the VM, was not needed: every step passed, locally and against namuroh-dev from namurim, which has the same shape as the production VM (A1, 4 OCPUs).

## Decision

**The image.** Keycloak 26.8.2, pinned by index digest, plus Oracle's `ojdbc17` and `orai18n` 23.26.2.0.0, fetched with `ADD --checksum`.
- **The driver follows Keycloak** (decided 2026-12-13): its version is always the one Keycloak's own `pom.xml` names for the release in use, as its `oracle-jdbc.version` property. Keycloak tests each release with that driver, so the two move together, in Keycloak's upgrade PR, as a tested pair. Following the newest driver on Maven Central instead would run pairings Keycloak never tested, through a second stream of PRs, for little gain: Keycloak's patch releases, about monthly, keep the lag short. How the driver files are updated: ADR 0016.
- Build options: `db=oracle`; `cache=local` (one instance, so no clustering and no `jdbc-ping` table); health and metrics.
- It runs `start --optimized --import-realm`. Readiness is HTTP 200 from `/health/ready` on the management port (9000), not the "started" log line, which comes before the schema is created.
- No custom code. The only addition to the stock image is the drivers. A plugin to retry colliding user IDs was tested and not adopted (S2, "Colliding user IDs").
- Upgrades are deliberate: a new version means a new digest, and comes as its own PR (Upgrades, below).

**The database.** Keycloak gets the schema `svc_keycloak` and the users of ADR 0002. The admin folder creates both (`_admin/007`–`011`), and both are on profile `svc_keycloak`: 5 sessions, with ADR 0002's password limits. The runtime user holds its 5 at all times. The owner signs in only during the owner run, while Keycloak is stopped, so it uses the seats Keycloak has freed; its pool opens connections as needed, up to 5 (revision 2026-12-13). Measured from an empty database: with up to 5 allowed, the owner run peaked at 4 sessions; with 2 it also succeeded, in the same time; with 1 it failed, since Liquibase holds one connection while another startup task waits for a second ("acquisition timeout"). A smaller cap was considered and not taken: it holds nothing back while Keycloak is stopped, and a later Keycloak release that needs more connections at startup would fail its owner run.
- **The owner, `svc_keycloak`,** has S1's owner privileges. That is enough for Keycloak's Liquibase to create its 101 tables.
- **Keycloak runs as the runtime user `svc_keycloak_app`.** It uses `--db-schema=SVC_KEYCLOAK` and `--spi-connections-jpa--quarkus--migration-strategy=validate`, with the owner's 23ai schema privileges granted in `svc_keycloak/001` and `002`, before Keycloak creates any table. It cannot change its schema.
  *Kept (revision 2026-12-23, #224):* every other runtime user has object grants on its own tables alone (ADR 0002, revision 2026-12-23). This one keeps its schema privileges, which reach every table in the schema: Keycloak's own, its changelog (`DATABASECHANGELOG`, `DATABASECHANGELOGLOCK`) and the runner's history, `SCHEMA_MIGRATIONS`, with its two rows (`svc_keycloak/001`, `002`). Three reasons:
  - **Its tables aren't the migrations'.** Keycloak's Liquibase creates them in the owner run, which runs after the migrations, and only when Keycloak's version changes. So a migration can't grant on them: on an empty database (CI, the local stack, a new environment) they don't exist yet when the migrations run, and an upgrade can add one with no migration.
  - **Which tables the runtime Keycloak uses is Keycloak's choice.** It reads and writes realms, clients, users, credentials, sessions, events and keys across most of its 101 tables, and an upgrade can add one it writes at once.
  - **A narrower grant protects little beside what it can't.** The runtime user must read and write every password hash, client secret and realm signing key, so a compromised runtime Keycloak can already sign a token for any user. Writing the runner's two-row history adds little to that.

  What the schema privileges still allow, and how each shows:
  - **Deleting a record:** both, or `002`'s, and the next deploy applies them again, which changes nothing; `001`'s alone, and the next deploy's migrations stop ("sorts before ... already applied").
  - **Changing a record's checksum, or recording a file that isn't on disk:** the next deploy's migrations stop, naming the file ("changed since it was applied", "applied, but missing from disk"), and so does every deploy after, until the record is fixed by hand.
  - **Recording a file before it's deployed,** with its checksum, taken from its open PR in this public repository: if no deploy runs in between, the runner finds it recorded and skips it, silently. **So a file added to `svc_keycloak/` is checked by its effect (a test, the fingerprint), never by its record alone.** None is planned.
  - **Changing Keycloak's changelog:** the next owner run skips or repeats Keycloak's own changesets, and Keycloak fails at its start or later, the same harm as changing any of its tables.

  Revisit if Keycloak's schema comes from the runner through `migration-strategy=manual` (Open, below): its grants could then follow in the same folder, as every other service's do.
- **The schema is named in capitals** (revision 2026-12-13, #21). Keycloak's index check passes `db-schema` to JDBC as written, and Oracle stores names in capitals, so in lower case it found no index and reported all of them missing.
- **The schema is created, and changed on each Keycloak upgrade, by one run as the owner** with `migration-strategy=update`. That run is a deploy step, like migrations (ADR 0003), so the owner's password stays out of the running service. Keycloak has no command that only migrates, so the run starts Keycloak, waits for `/health/ready` to answer 200, and stops it (`services/keycloak/owner-run.sh`). It also creates the first admin user: Keycloak does that only at its very first start, which is this run (revision 2026-12-13).
- **Keycloak never creates an index itself, and the runtime Keycloak's index check is the one that counts** (revision 2026-12-15, #142). At each start, Keycloak checks in the background that every index its changelogs name exists. With `migration-strategy=update` it may also create a missing one, online, on a database that reports itself as Enterprise. Indexes change only through the migrations or Keycloak's own Liquibase, so the owner run turns that off (`--spi-connections-jpa--quarkus--auto-create-missing-indexes=false`, in Keycloak 26.8.2's source); with `validate`, the runtime Keycloak never creates one. Locally, an owner run without the option took the check's cluster lock, which only the creating path takes; with it, none did. The owner run stops Keycloak under its check, which then logs "Unable to check for missing database indexes" (`ORA-17008: Closed connection`, production's first deploy, 2026-12-14). That warning is expected and harmless. The runtime Keycloak runs the same check in full. Any warning from it (a missing or invalid index, or a check that couldn't run) raises an alert through the alert channel (ADR 0015), and never fails a deploy: the hourly backup check reads the running Keycloak's log since its start and posts `keycloak_indexes_ok`, and its alarm fires on 0 (`deploy/README.md`, "Keycloak's index check").
- **Its pool is 5/5/5, pinned** (initial, minimum, maximum; `KC_DB_POOL_*`): it always holds 5 of the database's 30 sessions, so nothing else can take them (ADR 0010). S2 measured it at 1/1/5, where it held 3–5.

**Upgrades** (decided 2026-12-11). Each new release of Keycloak, and of Oracle's driver files, comes as its own PR, as for the Rust driver (ADR 0002): Keycloak's from Dependabot, the driver files' from the repo's own workflow (ADR 0016, issue #72). Two things differ from a service's upgrade:
1. **CI tests the upgrade itself,** not just the new version. It starts the old version to create its tables, runs the new version's owner run on top of them, then checks sign-in and the tokens' claims. *Built (revision 2026-12-13, #72):* `services/keycloak/upgrade-test.sh`, in CI's `keycloak` job whenever a PR changes Keycloak's image, with the base branch's Keycloak as the old one. It reads each phase's version from Keycloak's startup line, so it can't pass by running the new release twice.
2. **Rollback isn't a plain revert.** The owner run changes Keycloak's tables, and Keycloak doesn't support running an older version against a newer schema. So the deploy backs up Keycloak's schema just before the owner run, and rolling back means restoring that backup in place (ADR 0009), then going back to the release before and reverting the PR. Changes since the backup, such as new users, are lost. *Built (revision 2026-12-17, #206):* when the record's Keycloak is newer than the version its schema records, the deployer runs `migrate pre-upgrade-backup` after the migrations: a one-off job as `db_backup`, through the nightly's own procedure, of `SVC_KEYCLOAK` and `SVC_KEYCLOAK_APP` alone, encrypted, labeled with the dump password's version, under `pre-upgrade/`, kept 90 days. The runner waits up to 10 minutes and checks the outcome, the fingerprint, Data Pump's log and the uploaded objects, read back. Any failure stops the deploy before the owner run, Keycloak running as it was. The restore in place drops the schema's tables first, since an import replaces only the tables in the dump. *Tested on Oracle Free:* 26.8.2 backed up in 92 s, upgraded to 26.8.3, then restored: 102 tables in 60 s, the fingerprint matched, and 26.8.2 ran on it with sign-in passing. Not yet on Autonomous Database.

**Memory is bounded by configuration, not by the container limit.**
- `JAVA_OPTS_KC_HEAP=-Xms256m -Xmx512m` and `MALLOC_ARENA_MAX=2`.
- The container limit is 1400 MiB: the heap cap plus about 700 MiB of overhead, plus margin.
- The image's default heap, 70% of the limit, is not used: heap maximum plus overhead exceeds the limit at 1400 or 2000 MiB.

**Configuration as code.** One realm file per environment. In it:
- groups that mean "may use service X";
- clients, with their mappers on each client: `groups` (group membership, short names) and `namuroh_uid`. A `clientScopes` list is left out, since one in an import file may replace Keycloak's built-in scopes;
- secrets as `$(env:NAME)` placeholders, filled from the environment, or `$(file:UTF-8:/path)` from a file (revision 2026-12-13);
- for any user it creates, `"realmRoles": ["default-roles-namuroh"]`. Imported users get no default roles otherwise.

Test-only clients, such as S2's direct-grant `s2-check`, never go in a real environment's file.

**keycloak-config-cli applies the realm file, the first time and every time after** (decided 2026-12-13, #20). Keycloak's own import only creates a realm, and skips one that exists, so a change to the file would never reach an environment after its first start. keycloak-config-cli (6.6.0, tested against Keycloak 26.8.1), pinned by digest in `services/keycloak-config/`, runs as a deploy step once Keycloak is ready, and Keycloak starts without `--import-realm`.
- **It changes the realm in place.** Clients keep their internal IDs, so sessions and refresh tokens survive a change.
- **It deletes only what it created itself,** by its own record in realm attributes, and never users. Something added by hand in the console is left alone.
- **Realm settings are authoritative only where the file names them;** a setting left out keeps its value. So the file names each setting it means to own.
- **Every run applies the whole file** (decided 2026-12-16, #171). keycloak-config-cli's import cache, on by default, skips a file whose checksum matches its last run's, so a console edit to a setting the file names outlasted deploys. Both compose files set `IMPORT_CACHE_ENABLED=false`. It costs about 3 s per deploy (8 s against 5 s for a skipped run, local stack). Keycloak's test raises the realm's `accessTokenLifespan` through the admin API and checks that the next run of the same file resets it, and that a key provider added by hand survives.
- **The owner run sets the master realm's `frontendUrl` before keycloak-config signs in** (decided 2026-12-15, #141): changing it moves the master realm's token issuer, so keycloak-config setting it itself would fail at its next call. The master realm's file (`realm/*/master.json`) names the same value, so keycloak-config's write changes nothing.
- **Its release follows Keycloak's:** its tag names the Keycloak release it was tested against.
- **It signs in to the admin API** as the bootstrap admin for now (see "Replacing the bootstrap admin", below).
- **Alternatives tried on paper, not taken:** Keycloak's partial import can't delete, and changes an existing client only by deleting and recreating it, which drops its sessions; a script of our own would be ours to keep working through every Keycloak upgrade.

**`namuroh_uid` is Keycloak's user ID**, as the plan decides. The User Property mapper (`oidc-usermodel-property-mapper`, `user.attribute: id`) puts it into access and ID tokens. No attribute is stored, so S2's hand-set attribute and its user-profile entry go. S3 made this change (ADR 0005).

**The exit path.** `kc.sh export --users realm_file`, with Keycloak stopped, takes about 8 seconds. It writes:
- the realm, clients and groups;
- each user's ID, username, email, names, groups and attributes;
- password hashes: Argon2id v1.3, 5 iterations, 7168 KiB of memory, parallelism 1, a 32-byte hash and a 16-byte salt.

These are standard parameters. Another provider, or our own, can verify the hashes as they are, after converting the encoding (to a PHC string, for example). A partial import kept a user's explicit ID (checked 2026-12-10), so each `namuroh_uid` should survive a move to another Keycloak. A full realm import was not checked. A move to our own provider is a SQL job inside one database.

## Evidence

| Check | Local (Mac, Oracle Free 23.26.4) | Cloud (namurim → namuroh-dev) |
|---|---|---|
| Image | 660 MB, arm64 | 774 MB |
| Character set | AL32UTF8 / AL16UTF16 | Same |
| First start, schema creation included | About 50 s (about 36 s of it creating the schema) | 106 s (about 85 s) |
| Restart | 8 s; import skipped; a session from before still works | 12 s; the same |
| Realm, groups, clients, user from the file | Pass; and a rebuild from an empty database | Pass |
| Tokens carry `groups` and `namuroh_uid` | Pass | Pass |
| The user can't change `namuroh_uid` (account API) | 400 `error-user-attribute-read-only` | Same |
| Database sessions | 3–5; never above 5, even at 100 sign-ins at once | 4 idle; never above 5 |
| Runtime user, `validate` | All checks, a 1,000-sign-in burst and a restart pass | Not run |
| Export | 8 s; contents as above | Not run |

Memory, with no OOM kills and no failed sign-ins in any run:

| Configuration | Peak container | Heap retained after full GC | Not tracked by the JVM |
|---|---|---|---|
| Image default, 1400 MiB limit, local | 934 MiB | 138 → 169 MiB (200 → 20k sessions) | About 260 MiB |
| Heap cap and `MALLOC_ARENA_MAX=2`, local | 757 MiB | 141 → 165 MiB | 40 MiB |
| Heap cap and `MALLOC_ARENA_MAX=2`, cloud | 687 MiB | 96 → 113 MiB (200 → 10.8k sessions) | About 30 MiB |

- **The worst case with the cap** is about 920 MiB: 512 of heap, about 370 of JVM overhead and about 40 of other memory.
- **Sessions are bounded.** The retained heap stops growing at about 10,000 sessions, where the local sessions cache appears to cap.
- **Sign-ins are CPU-bound** (Argon2), not limited by the pool. On the VM's shape, Keycloak signs in about 50 users a second, using about 360% of 400% CPU. 100 users signing in at once wait about 2–3 s.

**Built in the local stack** (#86, 2026-12-13, arm64, Oracle Free 23.26.4), from an empty database through the owner run, checked in CI by `services/keycloak/test.sh`:

| Check | Result |
|---|---|
| The owner run, schema creation included | About 97 s, within profile `svc_keycloak`'s 5 sessions |
| Ready as the runtime user, after it | About 16 s |
| alice's token | The realm's issuer, whoami's audience, 300 s, `groups: ["whoami"]`, and her Keycloak user ID as `namuroh_uid` |
| whoami, with that token | 200, naming her; carol, in no group, 403 |
| Sessions | The runtime user holds 5, the owner none; a sixth is refused (`ORA-02391`) |
| The runtime user changing a table | Refused (`ORA-01031`) |
| Missing-index warnings | None, with the schema in capitals; every index, with it in lower case |
| `DBA_RECYCLEBIN` warnings | 75, during the owner run only |
| The realm, created by keycloak-config-cli (#20) | About 13 s; every check above passes against it |
| A changed realm file applied over the running realm, then the original again | A new group and display name take effect, then are removed and restored; the gateway's client keeps its internal ID; a refresh token survives both |
| An upgrade, 26.7.5 (driver 23.26.0) to 26.8.2 (driver 23.26.2) | The old owner run and realm about 100–145 s, the new owner run's upgrade about 30 s; every check passes on the new release |
| The owner run's sessions, by its pool's maximum | 5 allowed: peak 4, 111 s. 2: peak 2, 111 s. 1: failed after 33–39 s (no second connection) |

## Consequences

- Keycloak reserves 1400 MiB of the VM's 24 GB and 5 of the database's 30 sessions (ADR 0010 divides the rest).
- **Exports and schema backups are secrets.** Both hold client secrets in plain text and every password hash (S5).
- Every user import, including a future move, must grant roles explicitly.
- A first start in the cloud takes almost 2 minutes, so a fresh environment's deploy waits for readiness, not a fixed delay.
- Each Keycloak upgrade backs up its schema, then runs its owner run, before the new version starts; the deployer does both, and a failed backup stops the upgrade.
- Sign-ins top out at about 50 a second. The levers are more CPU or cheaper Argon2 parameters, not more connections.
- **`SVC_KEYCLOAK_APP` is the one runtime user with schema privileges** (revision 2026-12-23, #224). The backup check fails if the fingerprint's schema grants name any other user. A restore in place of Keycloak's schema leaves them as they are: they're held by the user, not carried by the schema's dump (ADR 0009).
- **Moves don't carry everything.** Exports leave out events, persisted sessions and revoked tokens, so users sign in again after a move. Passkeys probably need re-registering (the plan's "Keeping a later switch cheap").

## Alternatives considered

- **Keycloak signs in as its owner.** This is Keycloak's default: it creates and upgrades its own schema at every start, with one credential. Rejected for the reason in ADR 0002: owner rights let a running service drop or alter its tables, and the runtime user works.
- **Rauthy**, the plan's fallback, with its data on the VM and encrypted backups to Object Storage. Not needed. It would also give up one backup system for all data.
- **Object grants table by table for the runtime user** (revision 2026-12-23, #224). Not taken now; its cost:
  1. **A grant step after the owner run, as the owner,** granting `select, insert, update, delete` on each of its tables but `SCHEMA_MIGRATIONS` and Keycloak's changelog (`select` alone on `DATABASECHANGELOG`, which `validate` reads), and `select` on each sequence. It would run at every deploy, not only on upgrades, since a grant applies twice harmlessly and a deploy can't tell what an earlier one missed: in the deployer, the local stack, and CI's Keycloak test and upgrade test.
  2. **The revoke a release later.** The migrations run before the owner run, so revoking `001` and `002`'s privileges in the release that adds the grant step would leave the running Keycloak without them until the step ran, and with none at all on an empty database if the step failed. So it would take two releases: the grant step, then the revoke, one privilege a file, as `svc_whoami/005`–`008`.
  3. **About 400 object grants** in the fingerprint and the backup check (four on each of 101 tables), which change with each upgrade that adds a table.
  4. **A new way for an upgrade to fail after its owner run has passed:** a table the runtime Keycloak needs, with no grant, if the step is skipped or fails. Today a new table is covered as it's created.
  5. **A spike first:** which tables the runtime user reads and writes, measured with a unified audit policy on `SVC_KEYCLOAK_APP` over a start, sign-ins, realm changes through the admin API, the lockout checks and a restart; then Keycloak's test and upgrade test on table-by-table grants, with `DATABASECHANGELOG` read only. *Not run:* it was started on Oracle Free on 2026-12-22 and stopped when the host ran out of memory, before the owner run finished. So which tables Keycloak writes, and when it writes its lock table, come from Keycloak's design, not from a measurement here.
- **A trigger refusing writes to `svc_keycloak.schema_migrations`** from anyone but its owner (revision 2026-12-23, #224). The owner has no `create trigger` (`_admin/009`), and the admin user would need an `any` privilege to create one in another schema. It would also be a workaround beside the grant, not a narrower grant.
- **Moving `svc_keycloak/001` and `002` to the admin folder,** so the schema has no runner history (revision 2026-12-23, #224). The runner refuses a recorded file that's missing from disk, and ADR 0003 doesn't allow deleting an applied file.
- **A plugin that retries a colliding user ID.** It works, but it sits on an interface Keycloak calls internal, for an event too rare to matter. Today's failure is already safe (S2, "Colliding user IDs").

## Open, for Phase 1

- **Changing a realm after its first start.** *Decided (revision 2026-12-13, #20):* keycloak-config-cli (above).
- **The runtime user's false index warnings.** Keycloak reports 125 indexes as missing at every start, but all exist. *Resolved (revision 2026-12-13, #21):* the cause was the schema name's case, not the session's schema (above). Setting `CURRENT_SCHEMA` on each connection didn't help.
- **`migration-strategy=manual`** writes the upgrade SQL to a file, which our runner could apply, keeping all DDL in one tool. Not tried. The runner's statement splitting may not handle it (ADR 0003). It would also let the runtime user's grants follow Keycloak's tables in the same folder, as every other service's do (revision 2026-12-23, #224).
- **Not measured:** many users (the users cache has its own cap), more clients or realms, and stored events. S3 tried identity brokering, through a stand-in provider (ADR 0005).
- **What to watch:**
  - the retained heap (`jvm_gc_live_data_size_bytes`);
  - anonymous memory against the limit;
  - OOM kills;
  - GC pause time.

  *Done (revision 2026-12-16, #24):* the hourly backup check posts `keycloak_heap_live_ratio` (retained heap over the cap) and `keycloak_anon_ratio` (anonymous memory over the limit), and, as each hour's increase, `oom_kills` (the cgroup above Keycloak's), `keycloak_restarts`, `keycloak_full_gcs` and `keycloak_gc_pause_seconds`. Alarms: heap above 0.8, anonymous memory above 0.85, any OOM kill, restart or full GC, more than 60 s of GC pause in an hour, and the values absent for 3 hours. Micrometer's `jvm_gc_pause_seconds_max` covers only the last few minutes, and an OOM kill resets the container's own cgroup counter and Docker's `OOMKilled` at the restart, so counters that persist stand in for both. At about 47 sign-ins a second for a minute, Keycloak paused for GC 0.22 s, with no full GC.
- **The `DBA_RECYCLEBIN` warnings** at a first start (75 of them, harmless). *Documented as harmless (revision 2026-12-13, #25):* they come from the owner run only. Liquibase wants the view to fix constraint names when a dropped table is restored from the recycle bin, which nothing here does. The grant can't be made locally: SYSTEM doesn't hold it with grant option (`ORA-01031`). Whether ADMIN can grant it on Autonomous Database is untested.
- **Which driver version the driver workflow follows** (ADR 0016, #72). *Decided (revision 2026-12-13):* the version Keycloak's `pom.xml` names (above).
- **Replacing the bootstrap admin.** The owner run creates `bootstrap-admin` in the master realm, since Keycloak creates its first admin only at its very first start. Keycloak treats that account as temporary, to be replaced by a permanent admin. Who creates the permanent one, how it signs in, and when the bootstrap account is removed are not decided. Until then, production's owner run needs the bootstrap admin's password as well as the owner's, both from Vault through the deployer (ADR 0013).
