# S1 — One schema per service, direct SQL (spike, throwaway)

> **Archived.** This spike's code is under the tag `archive/spike-s1` (`git checkout archive/spike-s1`), and isn't reused in v2. The Run steps below need that checkout.

See `docs/PHASE_0_SPIKES.md`, S1. Not carried into Phase 1.

## Run (local target)

```sh
python3 -c 'import secrets;[print(f"{k}=Pw{secrets.token_hex(10)}") for k in ("ADMIN_PASSWORD","SVC_GO_PASSWORD","SVC_RUST_PASSWORD")]' > .env
docker compose up -d --build --wait db
docker compose run --rm --build migrate
docker compose up -d --build svc-go svc-rust
docker compose run --rm check
```

## Run (cloud target, step 5)

Needs S0's database: `namuroh-dev` in the `qweezy` tenancy (compartment `namuroh-dev`). `.env.cloud` (gitignored) holds `ADMIN_USER=admin`, `ADMIN_PASSWORD` (the database's ADMIN password), `DATA_TS=DATA`, new `SVC_GO_PASSWORD` and `SVC_RUST_PASSWORD`, and `DB_DSN`, the TLS connection string for the `_tp` service. Run from an address on the database's allow list.

```sh
docker compose -f compose.yaml -f compose.cloud.yaml --env-file .env.cloud run --rm --build migrate
docker compose -f compose.yaml -f compose.cloud.yaml --env-file .env.cloud up -d --build svc-go svc-rust
docker compose -f compose.yaml -f compose.cloud.yaml --env-file .env.cloud run --rm check
```

`compose.cloud.yaml` drops the local database and uses its own project name, so the local stack can keep running.

## Layout

- `migrate/` — v1's runner generalized: one folder per schema, run as that schema's owner; `SCHEMA_MIGRATIONS` table with SHA-256 per file; `{{NAME}}` filled from `MIG_NAME` env vars so passwords and the tablespace stay out of SQL.
- `migrations/_admin/` — runs as SYSTEM (ADMIN on Autonomous Database). `001` creates the schema owners with only CREATE SESSION/TABLE/SEQUENCE/VIEW and a quota; `002` creates a runtime user per service (`svc_go_app`, `svc_rust_app`) with only CREATE SESSION. `003` creates `keepalive`, also with only CREATE SESSION, for namurim's daily keep-alive query (Always Free stops a database after 7 days without activity).
- `migrations/svc_go/`, `migrations/svc_rust/` — each service's own tables (`001`), then `002`: the owner grants its runtime user SELECT/INSERT/UPDATE/DELETE on every table in the schema, now and later, with a 23ai schema privilege (`... ANY TABLE ON SCHEMA`).
- Services sign in as their runtime users and name tables through the owner's schema (`SCHEMA`); the owner accounts are used only by the migration runner.
- All three components take one `DB_DSN`, a full connect descriptor: plain TCP to the local container, TLS to the cloud.
- `svc-go/` — go-ora v2.9.0, `database/sql`, pool capped at 2. go-ora takes host, port and service from the descriptor but turns TLS on only through its `SSL` option, so the service sets it when the descriptor says `tcps`.
- `svc-rust/` — Oracle's `oracledb` 26.0.0-beta.6 (publisher: Oracle's anthony-tuininga; the 0.9.x versions are the unrelated older crate), one connection, std TCP listener.
- `check/check.py` — per service: signed in as the `_APP` user, insert/read-back, cross-schema read refused, and creating a table in its own schema refused.

## Results, local (2026-12-10, arm64, gvenzl/oracle-free:23.26.4-slim-faststart)

| Step | Result |
|---|---|
| Migrations apply per schema; re-run skips; edited applied file is refused | Pass |
| Go: insert + read back (`RETURNING ... INTO` works with go-ora) | Pass |
| Rust beta driver: connect, insert, commit, read back | Pass, first try, no Instant Client, no OpenSSL (rustls) |
| `svc_go` reads `svc_rust.items` and the reverse | Both refused, ORA-00942 |
| 200 sequential roundtrips each | 0 failures |
| Database sessions after the burst | 1 per service |

| | Image (uncompressed) | Idle memory | After 200 roundtrips |
|---|---|---|---|
| svc-go (distroless static) | 32.7 MB | 2.6 MiB | 6.2 MiB |
| svc-rust (distroless cc) | 59.3 MB | 0.6 MiB | 0.6 MiB |
| migrate (python slim) | 302 MB | runs and exits | |
| Oracle Free (dev only) | | 2.1 GiB | |

Memory is `docker stats` (cgroup) on rootless Docker; the Rust figure looks low and should be re-checked against RSS before it goes in an ADR.

## Results, cloud (2026-12-10, Always Free 26ai in San Jose, from the Mac over TLS without a wallet)

| Step | Result |
|---|---|
| Migrations apply per schema as ADMIN, then as each owner, into tablespace `DATA`; re-run skips | Pass |
| Go: insert + read back over TLS | Pass, first try |
| Rust beta driver: insert + read back over TLS | Pass, first try; its own root certificates (rustls with webpki-roots) |
| `svc_go` reads `svc_rust.items` and the reverse | Both refused, ORA-00942 |
| 200 sequential roundtrips each (insert, commit, read back) | 0 failures. Go: median 37 ms, p95 51 ms. Rust: median 39 ms, p95 53 ms |
| Database sessions after the burst | 1 per service; 3 user sessions in all, of Always Free's 30 |
| Memory after the burst (`docker stats`) | svc-go 8.0 MiB, svc-rust 1.6 MiB |

## Runtime users (2026-12-10, both targets)

Added as `002` migration files on databases where `001` had already run; the runner skipped `001` and applied `002`.

| Step | Local | Cloud |
|---|---|---|
| The owner grants its schema privilege itself (no extra privilege needed) | Pass | Pass |
| Services sign in as `SVC_GO_APP` / `SVC_RUST_APP`; insert (identity column, `RETURNING` in Go) and read back | Pass | Pass |
| Runtime user reads the other service's table | Refused, ORA-00942 | Refused, ORA-00942 |
| Runtime user creates a table in its own service's schema | Refused, ORA-01031 | Refused, ORA-01031 |
| A table the owner creates after the grant: runtime user inserts and selects with no new grant | Pass | Pass |
| Runtime user drops that table | Refused, ORA-01031 | Refused, ORA-01031 |

No sequence grant is needed for identity columns. Runtime users add no sessions: owners connect only while migrations run.

## Moved to `qweezy` (2026-12-10)

The `namuroh` tenancy now holds production only, so S0's database moved: `namuroh-dev` in the `qweezy` tenancy replaces `namuroh-p0`, which was deleted. Same release (23.26.4.1.0), same TLS-without-a-wallet setup, same allow list (Mac and namurim).

| Step | Result |
|---|---|
| All migrations (`_admin` `001`–`002`, each service `001`–`002`) on the empty database | Pass, applied in order |
| The 8 checks (as `SVC_*_APP`: insert and read back, the other schema refused, DDL refused) | All pass |
| Future-table probe: insert and select with no new grant; drop refused | Pass |
| 200 roundtrips each, on fresh connections | 0 failures. Go: median 35 ms, p95 47 ms. Rust: median 36 ms, p95 47 ms |

### Latency from the Mac varies per connection

A long-lived connection from the Mac sits at about 8 ms per round trip or about 45 ms, and keeps it until it reconnects. For a while that made the services look slow as runtime users (about 90 ms per statement, against 20 ms for a fresh owner connection). Ruled out, in order:

- **The runtime user.** The Go service restarted 4 times as each user: 15–17 ms every time.
- **Parsing as the runtime user.** Python with its statement cache off: 8 ms as either user.
- **The database.** Server statistics for the slow sessions: 2 round trips and 1 execute per health check, no errors, no server-side waits.
- **The drivers.** The same services against the local container: 0–3 ms. Recreating the slow containers brought them to 17 ms.

Python's own connections showed the same split. The cause is somewhere between the Mac and the database: Docker Desktop's network layer, the home connection, or the cloud's front end. Latency that matters for production should be measured from a VM in San Jose, such as namurim.

### From namurim, inside the region (2026-12-10)

namurim is an A1 VM in San Jose, like production's will be, and reaches `namuroh-dev` through its public endpoint, by the allow list. The same images, built on namurim, as the agent user in rootless Docker.

| Step | Result |
|---|---|
| Migrations (already applied) and the 8 checks | Up to date; all pass |
| Python, 3 fresh connections as `svc_go_app` | Connect 57–66 ms; `select 1 from dual` median 0.6–0.8 ms, max 2.7 ms |
| Health check, 50 each | Go median 2.7 ms, Rust 2.1 ms |
| 200 roundtrips each (insert, commit, read back) | 0 failures. Go: median 5.7 ms, p95 6.3 ms. Rust: median 4.8 ms, p95 5.6 ms |

No per-connection split here: all 3 connections behaved alike. A database round trip costs under 1 ms in the region, so a request can afford several queries. Connecting costs about 60 ms (TLS and sign-in), so services keep their connections open in a pool.

## Not yet done

- Oracle DDL commits implicitly, so a migration file that fails halfway is left partly applied and unrecorded. Rule for the ADR: one DDL change per file.