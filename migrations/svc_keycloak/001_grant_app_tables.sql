-- Granted before Keycloak creates its tables: a schema privilege covers
-- every table in the schema, now and after each upgrade (ADR 0002, ADR 0004).
grant select any table, insert any table, update any table, delete any table
  on schema svc_keycloak to svc_keycloak_app;
