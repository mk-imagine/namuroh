-- Keycloak's schema owner (ADR 0004). Only Keycloak's owner run signs in as
-- it, a deploy step that creates the schema and changes it on each upgrade.
create user svc_keycloak identified by "{{SVC_KEYCLOAK_PASSWORD}}"
  default tablespace {{DATA_TS}}
  quota unlimited on {{DATA_TS}}
  profile svc_keycloak;
