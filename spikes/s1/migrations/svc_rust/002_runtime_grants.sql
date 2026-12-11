-- Read and write on every table in this schema, now and later, for the
-- runtime user only (a schema privilege, new in 23ai). No DDL.
grant select any table, insert any table, update any table, delete any table
  on schema svc_rust to svc_rust_app;
