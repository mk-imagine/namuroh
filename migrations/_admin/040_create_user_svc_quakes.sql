-- Quake watch's schema owner (ADR 0002, Stage 3): only the migration runner
-- signs in as it.
create user svc_quakes identified by "{{SVC_QUAKES_PASSWORD}}"
  default tablespace {{DATA_TS}}
  quota unlimited on {{DATA_TS}}
  profile svc_owner;
