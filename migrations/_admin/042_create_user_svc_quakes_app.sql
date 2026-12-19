-- Quake watch's runtime user (ADR 0002): what the service signs in as. It
-- owns nothing; svc_quakes grants it what it reads and writes, table by
-- table (svc_quakes/005, 006). Capped at 3 sessions, its pool's maximum: 2
-- for requests and 1 for its job (ADR 0010: quake watch 3).
create user svc_quakes_app identified by "{{SVC_QUAKES_APP_PASSWORD}}"
  profile svc_app_3;
