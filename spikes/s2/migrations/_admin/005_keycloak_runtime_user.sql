-- Open question 2: can Keycloak run as a runtime user, as S1's services do?
-- svc_keycloak (the owner) keeps creating and upgrading the schema;
-- svc_keycloak_app only signs in. Its grants come from the owner, in
-- migrations/svc_keycloak/, after Keycloak has created its tables.
create user svc_keycloak_app identified by "{{SVC_KEYCLOAK_APP_PASSWORD}}";
grant create session to svc_keycloak_app;
