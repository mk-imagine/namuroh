-- Users that sign in only for a moment, one session at a time (ADR 0010):
-- the keep-alive (ADR 0001). Its session is borrowed from the services'
-- unused share. Password limits as svc_owner's (ADR 0002): a password that
-- expired or locked would stop the keep-alive, and the database with it.
create profile one_session limit
  sessions_per_user 1
  password_life_time unlimited
  password_rollover_time 1
  failed_login_attempts unlimited;
