-- Runtime users of services whose pool cap is 2, the default (ADR 0010). The
-- profile caps their sign-ins at their pool's maximum, so a pool set higher is
-- refused (ORA-02391) instead of taking other services' sessions.
create profile svc_app_2 limit
  sessions_per_user 2
  password_life_time unlimited;
