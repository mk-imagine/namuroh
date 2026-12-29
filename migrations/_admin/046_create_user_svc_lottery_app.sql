-- The lottery calculator's runtime user (ADR 0002): what the service signs in
-- as. It owns nothing; svc_lottery grants it what it reads, table by table
-- (svc_lottery/008 to 014). Capped at 3 sessions: 2 for requests and 1 for
-- background work, in two pools (ADR 0010: the lottery calculator 3).
create user svc_lottery_app identified by "{{SVC_LOTTERY_APP_PASSWORD}}"
  profile svc_app_3;
