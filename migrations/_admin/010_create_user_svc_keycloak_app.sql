-- What Keycloak signs in as (ADR 0004): it validates the schema, and reads
-- and writes its rows, but can't change a table.
create user svc_keycloak_app identified by "{{SVC_KEYCLOAK_APP_PASSWORD}}"
  profile svc_keycloak;
