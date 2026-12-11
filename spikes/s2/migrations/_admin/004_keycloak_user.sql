-- Keycloak's schema. Keycloak creates and upgrades its own tables at startup,
-- so it signs in as this owner (S1's services use separate runtime users).
-- The same privileges as S1's owners; whatever Keycloak needs beyond them is
-- a finding. Numbered 004 because the runner keys applied files by name, and
-- namuroh-dev's ADMIN history already holds S1's 001-003.
create user svc_keycloak identified by "{{SVC_KEYCLOAK_PASSWORD}}"
  default tablespace {{DATA_TS}} quota unlimited on {{DATA_TS}};
grant create session, create table, create sequence, create view to svc_keycloak;
