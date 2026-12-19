-- The runtime user reads the feed's state with every list, and the job
-- updates it, locking the row first (SELECT ... FOR UPDATE, which SELECT
-- allows). It never adds or removes a source: that's a migration. An object
-- grant, as 005's.
grant select, update on feed_state to svc_quakes_app;
