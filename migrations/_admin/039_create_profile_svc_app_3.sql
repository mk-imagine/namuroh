-- Runtime users of services whose pool cap is 3 (ADR 0010): a service with a
-- scheduled job takes one more session for it, so 2 for requests and 1 for
-- the job (ADR 0021). Quake watch is the first. Password limits as
-- svc_app_2's, for the same reasons (ADR 0002).
create profile svc_app_3 limit
  sessions_per_user 3
  password_life_time unlimited
  password_rollover_time 1
  failed_login_attempts unlimited;
