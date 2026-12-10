-- A runtime user per service. It signs in and reads and writes its
-- service's tables (granted by the owner in the service's own folder), but
-- owns nothing and cannot change any table definition. The owner account
-- is then used only to apply migrations.
create user svc_go_app identified by "{{SVC_GO_APP_PASSWORD}}";
grant create session to svc_go_app;

create user svc_rust_app identified by "{{SVC_RUST_APP_PASSWORD}}";
grant create session to svc_rust_app;
