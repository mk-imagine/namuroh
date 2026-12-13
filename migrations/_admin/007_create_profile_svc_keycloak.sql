-- Keycloak's users (ADR 0010): its runtime user holds 5 sessions, pinned, at
-- all times; its owner uses up to 5 during its owner run, while Keycloak is
-- stopped. Password limits as svc_owner's (ADR 0002).
create profile svc_keycloak limit
  sessions_per_user 5
  password_life_time unlimited
  password_rollover_time 1
  failed_login_attempts unlimited;
