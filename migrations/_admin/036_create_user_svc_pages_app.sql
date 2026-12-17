-- The pages service's runtime user (ADR 0002): what the service signs in as.
-- It owns nothing; svc_pages grants it what it reads. Capped at 2 sessions,
-- its pool's maximum (ADR 0010: pages 2).
create user svc_pages_app identified by "{{SVC_PAGES_APP_PASSWORD}}"
  profile svc_app_2;
