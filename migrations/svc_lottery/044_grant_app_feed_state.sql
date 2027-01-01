-- The job reads the state and locks its row before it writes (SELECT ... FOR
-- UPDATE NOWAIT), which needs SELECT: READ, the rules' privilege (024 to
-- 031), allows no lock. It never adds or removes a source: that's a
-- migration. An object grant, as 008 says why.
grant select, update on feed_state to svc_lottery_app;
