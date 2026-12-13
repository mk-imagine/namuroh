-- Read and write on every table in this schema, now and later, for the
-- runtime user only: a schema privilege (ADR 0002). No DDL.
grant select any table, insert any table, update any table, delete any table
  on schema svc_whoami to svc_whoami_app;
