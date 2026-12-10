# ADR 0002: Database access per language

**Status:** Proposed (AI, 2026-12-10), for Mark's review. The runtime-user question below is still open.
**Spike:** S1. Results in `spikes/s1/README.md` (branch `spike/s1-schemas`).

## Context

Services in several languages each own one schema on the same database. Each needs a driver that is light, runs in Docker on arm64, needs no Oracle client library (Instant Client), and works locally and against Always Free over TLS (ADR 0001).

## Decision

**One schema per service, owned by that service's own database user.** The owner gets only `CREATE SESSION`, `CREATE TABLE`, `CREATE SEQUENCE`, `CREATE VIEW` and a quota on the data tablespace: no `ANY` privileges, no roles, and no grants on other schemas.

**Drivers:**

| Language | Driver | Notes |
|---|---|---|
| Go | go-ora v2 (v2.9.0), through `database/sql` | Pure Go. Use `BuildJDBC` with the descriptor, and set its `SSL` option when the descriptor says `tcps` |
| Rust | Oracle's `oracledb` crate, pinned exactly (`=26.0.0-beta.6`) | Pure Rust; TLS through rustls with its own root certificates; no OpenSSL. Published by Oracle (the 0.9.x versions are an unrelated older crate). Fallback: `oracle-rs` |
| Python | python-oracledb, thin mode (26.2.0) | Used by the migration runner and the S0 check |
| TypeScript | node-oracledb, thin mode | Not exercised yet. Check it when the first TypeScript service needs the database |

**Shared conventions:**
- Every component takes one `DB_DSN`, a full connect descriptor: plain TCP to the local container, TLS to the cloud.
- Pools are capped at 2 connections per service. The connection budget ADR sets the final number.

## Evidence

Measured on both targets: the local container (arm64) and Always Free over TLS from the Mac.

| Check | Local | Cloud |
|---|---|---|
| Insert and read back, Go and Rust | Pass | Pass, first try |
| Each service reading the other's table | Refused, ORA-00942 | Refused, ORA-00942 |
| 200 sequential roundtrips per service | 0 failures | 0 failures; median 37 ms (Go), 39 ms (Rust) |
| Database sessions after the burst | 1 per service | 1 per service |

Sizes and memory:

| | Image (uncompressed) | Memory |
|---|---|---|
| svc-go (distroless static) | 32.7 MB | RSS about 5.6 MiB after the cloud burst |
| svc-rust (distroless cc) | 59.3 MB | RSS about 0.4 MiB; its whole address space is about 6 MB |

The low Rust figure was checked against RSS, as S1 asked. It is real, not an artifact of how `docker stats` counts.

## Consequences

- No service needs Instant Client or OpenSSL, so images stay small and need no Oracle downloads.
- The Rust driver is a beta. It is pinned exactly, and upgrades are deliberate. If a beta release breaks something, try `oracle-rs` before Instant Client.
- Isolation is enforced by the database, not by convention: a service's credentials cannot read another service's tables.

## Open

- **Separate runtime user per service.** Should a service run as its schema owner (as in S1), or as an app user with only DML grants on the owner's tables, keeping DDL rights for migrations? Try it before accepting this ADR. The isolation result holds either way.
- **The Rust driver's pool.** The crate has a pool type, but S1 used one connection.
