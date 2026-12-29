-- The runtime user reads the games, and changes nothing: rules change by
-- migration alone (ADR 0025). An object grant on the one table, by its
-- owner, never a schema privilege (ADR 0002, #224): "select any table on
-- schema svc_lottery" would also reach this schema's migration history
-- (SCHEMA_MIGRATIONS) and every table added later, a user's tickets among
-- them. Here, not in _admin, which runs before the table exists on a fresh
-- database; the schema's dump carries its owner's grants.
grant select on games to svc_lottery_app;
