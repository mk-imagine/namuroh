-- An owner's privileges (ADR 0002): enough for Keycloak to create its tables.
grant create session, create table, create sequence, create view to svc_keycloak;
