# ADR 0001: Database version and connection mode

**Status:** Accepted (2026-12-11). Proposed 2026-12-10. **Revised 2026-12-15** (proposed and accepted the same day): production's keep-alive user made by the admin folder, and its daily run on the VM with its alarms (#90).
**Spike:** S0, with S1 step 5. Results in `spikes/s0/README.md` and `spikes/s1/README.md`.

## Context

All data lives on Autonomous Database, Always Free, in the `namuroh` tenancy's home region, San Jose. S0 had to settle which database version to use and how clients connect.

Production runs only on a cloud database in the `namuroh` tenancy, and that tenancy holds nothing else. Development uses two kinds of database, neither holding real data:

- **Local containers (Oracle Database Free)** wherever code is developed or tested: on namurim, on the Mac, and in each CI run. Tests need databases they can create, fill and throw away, many at once, which Always Free can't provide: 2 databases per tenancy, 30 sessions each, and an IP allow list that CI's hosted runners can't get onto.
- **Always Free databases in the `qweezy` tenancy** (compartment `namuroh-dev`), for anything that needs a real cloud database. `qweezy` is also in San Jose and is where namurim runs, so its 2 free databases sit on the development side of the boundary.

In San Jose, the Always Free create dialog offers 26ai (the default) and 19c. Oracle Database Free exists only for the 23ai/26ai line, so 19c in the cloud would mean testing against a different version than production runs.

Autonomous Database offers two ways to connect:
- **Mutual TLS (mTLS):** each client holds a wallet, port 1522. Required when access is open to everywhere.
- **TLS without a wallet:** port 1521, allowed only when access is limited to an access control list (ACL) of IP addresses.

## Decision

1. **26ai everywhere.** Production runs only on Always Free 26ai in the `namuroh` tenancy. Development uses the same release: on 2026-12-10 the cloud databases and the local container (`gvenzl/oracle-free:23.26.4-slim-faststart`) all ran 23.26.4.1.0.
2. **TLS without a wallet, with an IP allow list, and mTLS not required.** Every client connects with a full connect descriptor (`DB_DSN`) using `protocol=tcps` on port 1521.
3. **Three stages, the same migration files in each** (decided 2026-12-10):
   1. **Local**, for development and CI: disposable containers, usually rebuilt from empty.
   2. **`namuroh-dev`**, for pre-production checks against a real cloud database: TLS, the allow list, Always Free's limits, and Oracle's patch level, which moves on its own while the local image stays pinned. It is long-lived, so it is where each migration first runs against tables that already hold data. Checks run from namurim or the Mac, since CI's hosted runners can't get onto its allow list.
   3. **`namuroh`**, production.

## Evidence

- S0: python-oracledb 26.2.0 (thin), in Docker on the Mac, connected as ADMIN over TLS without a wallet. The session reported `tcps` and the client IP on the allow list.
- S1 step 5: the migration runner (Python), the Go service (go-ora) and the Rust service (Oracle's `oracledb` crate) all worked over the same TLS descriptor on the first try. 200 roundtrips per service with 0 failures, median about 38 ms from the Mac.
- Both ran on two databases: first `namuroh-p0` in the `namuroh` tenancy, then `namuroh-dev` in `qweezy` (the same release), where all S1 checks passed again.
- **Latency from the Mac varies per connection.** A long-lived connection sits at about 8 ms or about 45 ms per round trip until it reconnects, in every driver. The database showed no server-side waits, so the cause lies between the Mac and the database. These figures don't predict production's.
- **From namurim, inside the region:** a query takes 0.6–0.8 ms and a new connection about 60 ms, the same on every connection. The services' insert-commit-read roundtrips took a median of 5.7 ms (Go) and 4.8 ms (Rust), with 0 failures in 200 each. Production's VM will be in the same region.

## Consequences

- **No wallets.** Nothing to download, distribute to each client, or rotate.
- **Every client's public IP must be on the list.** Always Free offers neither the VCN option nor private endpoints, so this includes the production VM in Phase 1. Give it a reserved public IP so its entry doesn't go stale.
  - The Mac's home IP can change; update the list when it does.
  - GitHub's hosted runners have no fixed addresses, so CI can't reach the cloud database. CI tests run against the local container instead, which the plan already assumes (open question 4).
- **namurim reaches development databases only.** The `qweezy` databases allow namurim and the Mac, and their credentials live on namurim for always-on development: since 2026-12-10, `namuroh-dev`'s are in a gitignored file only the agent user can read. Production credentials never reach namurim, and its IP stays off production's list. Its agents run unreviewed code and read untrusted text (web pages, issues, dependencies), so any secret on that machine should be treated as one prompt injection or bad dependency away from exposure. That is why namurim has its own tenancy (namurim decision 3, and open question 3 in the plan).
- **Production data never leaves the `namuroh` tenancy.** Restore drills of production backups go to `namuroh`'s second Always Free slot, created for the drill and deleted afterward. A local database on the Mac can't take them: Oracle Free refuses a dump from Autonomous Database (ADR 0009). They never go to `qweezy` or namurim. A database password doesn't protect against whoever administers the tenancy: anyone with OCI rights there can reset ADMIN's password or clone the database. So a restored copy is only as safe as every credential for its tenancy.
- **The list filters by IP only.** Database passwords remain the real protection, so each service gets its own user and password (ADR 0002).
- **go-ora needs its `SSL` option.** It ignores the descriptor's protocol when deciding on TLS. The other drivers follow the descriptor.
- **mTLS stays available as a fallback.** Turning it on is a console switch plus a wallet download, and the migration runner already accepts a wallet (`TNS_ADMIN`).
- **Every database gets a daily keep-alive.** Always Free stops a database after 7 days without activity, and may permanently delete one that stays stopped for 90 days. Oracle's docs say a connection that runs SQL resets the count.
  - The keep-alive signs in once a day as `keepalive`, a user that can only sign in, and runs one query.
  - Production's `keepalive` is made by the admin folder (`migrations/_admin/027`, profile `one_session`), its password in Vault (`db-keepalive`). Its keep-alive runs daily on the VM (`deploy/deployer/keepalive.sh`, #90), posting `keepalive_ok`. Alarms: a failed run, and no pass in 50 hours (revision 2026-12-15).
  - Oracle's 4 Always Free warning events (stop and termination reminders, and the stop or termination itself) are emailed through an Events rule and a Notifications topic.
  - `namuroh-dev`'s keep-alive runs on namurim (namurim decision 59). Production's runs on production's own server, with its own rule and topic in `namuroh` (Phase 1).

## Not yet verified

- That a connection from an address off the list is refused.
- mTLS with a wallet, for any of the three drivers.
- That Oracle's warning emails arrive. The events have not fired yet, and the email subscription is Pending until confirmed.

## Open, for Phase 1

None. Its one item, a copy of backups outside `namuroh`, moved to ADR 0009 (issue #58). S5 showed that Data Pump encrypts its files on Always Free.
