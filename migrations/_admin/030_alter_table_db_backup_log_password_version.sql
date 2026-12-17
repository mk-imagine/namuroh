-- The dump password's Vault version that encrypted each run's dump (ADR
-- 0009, #169), also uploaded beside the dump, as <name>.version, so a
-- restore fetches exactly that version. Empty when the dump isn't
-- encrypted (Oracle Free), or its password row has no version.
alter table db_backup.backup_log add (password_version number)
