-- The runtime user reads and adds notes, and nothing else: GET /notes and
-- POST /notes. An object grant on the one table, by its owner (ADR 0020's
-- revision, #224), replacing 003's schema privilege, which also reaches this
-- schema's migration history (SCHEMA_MIGRATIONS) and every table added
-- later; 005 to 008 revoke it. Granted first, so the running service never
-- lacks either. No update or delete: whoami never changes or removes a
-- note. The identity column needs no sequence grant. No DDL.
grant select, insert on notes to svc_whoami_app;
