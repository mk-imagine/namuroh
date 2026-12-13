-- Schema owners sign in only to apply migrations, one session at a time
-- (ADR 0010). Password limits (ADR 0002):
-- - passwords don't expire: nobody would be prompted, and a deploy that can't
--   sign in fails; rotation runs from a runbook instead (ADR 0013);
-- - a changed password leaves the old one working for a day, so a rotation
--   needs no downtime;
-- - failed sign-ins never lock the account: a wrong password in one deploy
--   would otherwise lock it for a day, and the network allow list and long
--   random passwords already make guessing impractical.
create profile svc_owner limit
  sessions_per_user 1
  password_life_time unlimited
  password_rollover_time 1
  failed_login_attempts unlimited;
