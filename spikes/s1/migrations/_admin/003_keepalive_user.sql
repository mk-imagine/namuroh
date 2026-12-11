-- A user that only signs in. A daily job on namurim connects as it and runs
-- one query, so Always Free never sees 7 days without activity (it stops the
-- database then, and may delete one that stays stopped for 90 days).
create user keepalive identified by "{{KEEPALIVE_PASSWORD}}";
grant create session to keepalive;
