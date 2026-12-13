-- Schema owners sign in only to apply migrations, one session at a time
-- (ADR 0010). Their passwords don't expire: a deploy that can't sign in is
-- worse than a rotation we schedule ourselves.
create profile svc_owner limit
  sessions_per_user 1
  password_life_time unlimited;
