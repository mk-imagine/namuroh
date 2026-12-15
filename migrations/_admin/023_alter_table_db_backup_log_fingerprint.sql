-- Each run's fingerprint (ADR 0009, the drill): what the backup holds, as
-- JSON, for the restore drill to compare a restored copy with. Also uploaded
-- beside the dump, as <name>.json.
alter table db_backup.backup_log add (fingerprint clob)
