-- Run as svc_keycloak. 23ai schema privileges cover tables Keycloak adds in
-- later upgrades too, as in S1's 002_runtime_grants.sql.
grant select any table, insert any table, update any table, delete any table
  on schema svc_keycloak to svc_keycloak_app;
grant select any sequence on schema svc_keycloak to svc_keycloak_app;
