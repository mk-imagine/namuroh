-- The runtime user only reads these eight tables, so it gets the READ
-- privilege on each: queries, and nothing more. SELECT, from 008 to 014 and
-- 016, also takes locks (LOCK TABLE, SELECT ... FOR UPDATE), which the
-- service never does. READ is granted first, by 024 to 031, and only then
-- does SELECT go, by 032 to 039, so the running service can read every table
-- throughout. An object grant by the table's owner, as 008 says why.
grant read on games to svc_lottery_app;
