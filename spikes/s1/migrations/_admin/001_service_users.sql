-- One schema per service. Each owner gets only what it needs to own its
-- tables: no ANY privileges, no roles, no grants on other schemas.
create user svc_go identified by "{{SVC_GO_PASSWORD}}"
  default tablespace {{DATA_TS}} quota unlimited on {{DATA_TS}};
grant create session, create table, create sequence, create view to svc_go;

create user svc_rust identified by "{{SVC_RUST_PASSWORD}}"
  default tablespace {{DATA_TS}} quota unlimited on {{DATA_TS}};
grant create session, create table, create sequence, create view to svc_rust;
