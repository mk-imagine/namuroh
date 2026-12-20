-- Enough to own tables, and no more: no ANY privileges, no roles (ADR 0002).
grant create session, create table, create sequence, create view to svc_pyspike;
