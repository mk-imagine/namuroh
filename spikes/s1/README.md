# S1 — One schema per service, direct SQL (spike, throwaway)

See `docs/PHASE_0_SPIKES.md`, S1. Not carried into Phase 1.

## Run (local target)

```sh
python3 -c 'import secrets;[print(f"{k}=Pw{secrets.token_hex(10)}") for k in ("ADMIN_PASSWORD","SVC_GO_PASSWORD","SVC_RUST_PASSWORD")]' > .env
docker compose up -d --build --wait db
docker compose run --rm --build migrate
docker compose up -d --build svc-go svc-rust
docker compose run --rm check
```

## Layout

- `migrate/` — v1's runner generalized: one folder per schema, run as that schema's owner; `SCHEMA_MIGRATIONS` table with SHA-256 per file; `{{NAME}}` filled from `MIG_NAME` env vars so passwords and the tablespace stay out of SQL.
- `migrations/_admin/` — runs as SYSTEM (ADMIN on Autonomous Database); creates the service users with only CREATE SESSION/TABLE/SEQUENCE/VIEW and a quota.
- `migrations/svc_go/`, `migrations/svc_rust/` — each service's own tables.
- `svc-go/` — go-ora v2.9.0, `database/sql`, pool capped at 2.
- `svc-rust/` — Oracle's `oracledb` 26.0.0-beta.6 (publisher: Oracle's anthony-tuininga; the 0.9.x versions are the unrelated older crate), one connection, std TCP listener.
- `check/check.py` — health, insert/read-back, and cross-schema read per service.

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

## Not yet done

- Step 5: repeat against the cloud database (needs S0).
- Separate runtime user per service (owner holds the tables, app user gets only DML grants). Worth trying before the ADR; the isolation result above holds either way.
- Oracle DDL commits implicitly, so a migration file that fails halfway is left partly applied and unrecorded. Rule for the ADR: one DDL change per file.
