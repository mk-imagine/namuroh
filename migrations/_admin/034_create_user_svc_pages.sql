-- The pages service's schema owner (ADR 0002, Stage 2): only the migration
-- runner signs in as it.
create user svc_pages identified by "{{SVC_PAGES_PASSWORD}}"
  default tablespace {{DATA_TS}}
  quota unlimited on {{DATA_TS}}
  profile svc_owner;
