-- Read on every table in this schema, now and later, for the runtime user
-- only: a schema privilege (ADR 0002). Slice 1 only reads; editing grants
-- writes when it arrives. No DDL.
grant select any table on schema svc_pages to svc_pages_app;
