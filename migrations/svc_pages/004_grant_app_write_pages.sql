-- Editing (Stage 2's second slice): the runtime user writes pages, and only
-- pages. An object grant on the one table, by its owner, not a schema
-- privilege like 003's read: "insert any table on schema svc_pages" would
-- also let the service write this schema's migration history
-- (SCHEMA_MIGRATIONS) and every table added later. Here, not in _admin,
-- which runs before the table exists on a fresh database; a schema's dump
-- carries its owner's grants. No DDL.
grant insert, update, delete on pages to svc_pages_app;
