# S0 — Cloud database setup (spike, throwaway)

> **Archived.** This spike's code is under the tag `archive/spike-s0` (`git checkout archive/spike-s0`), and isn't reused in v2. The Run steps below need that checkout.

See `docs/PHASE_0_SPIKES.md`, S0. Not carried into Phase 1.

## The database

- Tenancy `qweezy` (namurim's), home region San Jose (`us-sanjose-1`). The `namuroh` tenancy holds production only (ADR 0001).
- Compartment `namuroh-dev`, for development databases with disposable data.
- `namuroh-dev` (database name `namurohdev`): Always Free, Transaction Processing, 26ai.
- Network: secure access from allowed IPs only, namely the Mac's public IP and namurim's (`163.192.52.20`). mTLS is not required, so clients connect over TLS without a wallet (port 1521). The wallet still works for mTLS (port 1522).
- First created as `namuroh-p0` in a `phase0` compartment of the `namuroh` tenancy, then moved here the same day. `namuroh-p0` and `phase0` were deleted.

## Run

`.env` (gitignored) holds `ADB_ADMIN_PASSWORD` and `ADB_DSN`, the TLS connection string for `namurohdev_tp` from the console's Database connection panel with TLS selected.

```sh
docker build -t namuroh-s0-connect .
docker run --rm --env-file .env namuroh-s0-connect
```

## Results (2026-12-10)

| Step | Result |
|---|---|
| Always Free 26ai offered in San Jose | Yes: the create dialog offers 26ai (default) and 19c |
| Create | Available about 3 minutes after submitting |
| python-oracledb 26.2.0 (thin) in Docker, TLS without a wallet, from the Mac | Pass: `tcps`, `_tp` service, server 23.26.4.1.0 |
| The same, against `namuroh-dev` in `qweezy` | Pass, server 23.26.4.1.0 |

The cloud server runs 23.26.4.1.0, the same release as S1's local `gvenzl/oracle-free:23.26.4` image.

## Console notes

- The create form defaults to a paid database: Always Free off, 2 ECPUs, 1 TB, compute autoscaling on. Check the Always Free switch before submitting.
- Turning Always Free on resets the workload type to Lakehouse, so choose Transaction Processing afterward.
- mTLS can be turned off only with allowed-IP access; access from everywhere forces mTLS.
- The connection panel lists the mTLS strings (port 1522) first. Switch it to TLS for the port 1521 strings.

## Not yet done

- A connection from namurim. Its IP is allowed, but the password isn't there.
- A connection from an address not on the list, to confirm it is refused.
- mTLS with the wallet.

S1 step 5 (the Go and Rust services and migrations) passed against both databases; see `spikes/s1/README.md`. The ADR is `docs/adr/0001-database-version-and-connection-mode.md`.
