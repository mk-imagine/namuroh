-- The runtime user reads pages through an object grant on the table, by its
-- owner, as 004's writes are (ADR 0020's revision, #224), replacing 003's
-- schema privilege, which also reads this schema's migration history
-- (SCHEMA_MIGRATIONS) and every table added later; 006 revokes it. Granted
-- first, so the running service never lacks either. No DDL.
grant select on pages to svc_pages_app;
