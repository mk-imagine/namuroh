# ADR 0001: Database version and connection mode

**Status:** Proposed (AI, 2026-12-10), for Mark's review
**Spike:** S0, with S1 step 5. Results in `spikes/s0/README.md` (branch `spike/s0-cloud-db`) and `spikes/s1/README.md` (branch `spike/s1-schemas`).

## Context

All data lives on Autonomous Database, Always Free, in the `namuroh` tenancy's home region, San Jose. S0 had to settle which database version to use and how clients connect.

In San Jose, the Always Free create dialog offers 26ai (the default) and 19c. Oracle Database Free, the local container, exists only for the 23ai/26ai line, so 19c in the cloud would mean developing against a different version locally.

Autonomous Database offers two ways to connect:
- **Mutual TLS (mTLS):** each client holds a wallet, port 1522. Required when access is open to everywhere.
- **TLS without a wallet:** port 1521, allowed only when access is limited to an access control list (ACL) of IP addresses.

## Decision

1. **26ai, in the cloud and locally.** On 2026-12-10 the cloud database ran 23.26.4.1.0, the same release as the local `gvenzl/oracle-free:23.26.4-slim-faststart` image.
2. **TLS without a wallet, with an IP allow list, and mTLS not required.** Every client connects with a full connect descriptor (`DB_DSN`) using `protocol=tcps` on port 1521.

## Evidence

- S0: python-oracledb 26.2.0 (thin), in Docker on the Mac, connected as ADMIN over TLS without a wallet. The session reported `tcps` and the client IP on the allow list.
- S1 step 5: the migration runner (Python), the Go service (go-ora) and the Rust service (Oracle's `oracledb` crate) all worked over the same TLS descriptor on the first try. 200 roundtrips per service with 0 failures, median about 38 ms from the Mac.

## Consequences

- **No wallets.** Nothing to download, distribute to each client, or rotate.
- **Every client's public IP must be on the list.** Always Free offers neither the VCN option nor private endpoints, so this includes the production VM in Phase 1. Give it a reserved public IP so its entry doesn't go stale.
  - The Mac's home IP can change; update the list when it does.
  - GitHub's hosted runners have no fixed addresses, so CI can't reach the cloud database. CI tests run against the local container instead, which the plan already assumes (open question 4).
- **namurim is on the Phase 0 list only.** Leave it off production's list, matching the rule that production credentials never reach namurim (open question 3).
- **The list filters by IP only.** Database passwords remain the real protection, so each service gets its own user and password (ADR 0002).
- **go-ora needs its `SSL` option.** It ignores the descriptor's protocol when deciding on TLS. The other drivers follow the descriptor.
- **mTLS stays available as a fallback.** Turning it on is a console switch plus a wallet download, and the migration runner already accepts a wallet (`TNS_ADMIN`).

## Not yet verified

- That a connection from an address off the list is refused.
- mTLS with a wallet, for any of the three drivers.
- namurim as a client. Its IP is on the list, but the password isn't there.
