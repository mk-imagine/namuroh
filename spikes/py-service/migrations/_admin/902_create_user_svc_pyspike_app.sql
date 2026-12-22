-- The spike's runtime user (ADR 0002), capped at 3 sessions as the lottery
-- calculator is planned (ADR 0010: 2 for requests, 1 for its jobs). It owns
-- nothing; svc_pyspike grants it what it reads and writes, table by table.
create user svc_pyspike_app identified by "{{SVC_PYSPIKE_APP_PASSWORD}}"
  profile svc_app_3;
