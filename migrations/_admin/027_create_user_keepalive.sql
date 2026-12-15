-- The keep-alive's user (ADR 0001): it signs in once a day from production's
-- VM and runs one query, so Always Free never stops the database for want of
-- activity. It owns nothing and can only sign in.
create user keepalive identified by "{{KEEPALIVE_PASSWORD}}"
  profile one_session;
