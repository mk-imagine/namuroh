-- Each dump password's Vault version number (db-backup-dump; ADR 0009, #169).
-- The runner stores Vault's current version at every run, as a new row when
-- the newest row's version differs (tools/migrate/migrate.py), so a
-- rotation is a new Vault version, then a deploy. 019's row has none.
alter table db_backup.backup_secret add (version number)
