# ADR 0003: Migrations

**Status:** Proposed (AI, 2026-12-10), for Mark's review
**Spike:** S1. The runner is `spikes/s1/migrate/` (branch `spike/s1-schemas`).

## Context

Each service owns a schema (ADR 0002), and its tables change over time. The tool that applies those changes must work locally and on Always Free. The plan rules out Java tools such as Flyway and Liquibase, and prefers v1's Python runner, generalized.

## Decision

A small Python runner (python-oracledb, thin mode), run in Docker:

- **One folder per schema, applied as that schema's owner,** so a migration can change only its own schema.
- **An admin folder** runs as SYSTEM locally and ADMIN in the cloud. It creates the service users with their minimal grants (ADR 0002).
- **Tracking:** applied files are recorded in a `SCHEMA_MIGRATIONS` table in each schema, with a SHA-256 of each file. Applied files are skipped. An applied file whose contents changed is an error.
- **Forward only.** There are no down migrations; a fix is a new file.
- **Placeholders:** `{{NAME}}` is filled from the environment variable `MIG_NAME`. Passwords and per-environment values stay out of the SQL files, such as the tablespace (`USERS` locally, `DATA` in the cloud). The checksum covers the unfilled text.
- **One DDL change per file.** Oracle commits DDL immediately, so a file that fails halfway stays partly applied and unrecorded.

Phase 1 rebuilds the runner from this design; the spike code is not carried over.

## Evidence

- Locally: applied per schema, a rerun skipped everything, and an edited applied file was refused.
- In the cloud: applied as ADMIN, then as each owner, into tablespace `DATA`, in about 3 seconds. A rerun skipped everything.

## Consequences

- No JVM, and one small tool every language shares. The runner image (302 MB, Python slim) is only used for running migrations, never by a running service.
- Each schema's history lives in its own schema, so a Data Pump backup of a schema (S5) carries its migration history with it.
- Running the admin folder needs the ADMIN password, so keep its use to whatever applies migrations in Phase 1.

## Open, for Phase 1

- What applies migrations: a deploy step before new service versions start, or each service at startup. A deploy step keeps DDL rights and the ADMIN password out of running services.
- Whether to add a check that fails when a migration file has more than one DDL statement.
