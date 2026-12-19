-- The runtime user reads and writes quakes: the job's upsert and cleanup,
-- and the reads. An object grant on the one table, by its owner, never a
-- schema privilege (ADR 0020's revision, #224): "... any table on schema
-- svc_quakes" would also reach this schema's migration history
-- (SCHEMA_MIGRATIONS) and every table added later. Here, not in _admin,
-- which runs before the table exists on a fresh database; the schema's dump
-- carries its owner's grants. No DDL.
grant select, insert, update, delete on quakes to svc_quakes_app;
