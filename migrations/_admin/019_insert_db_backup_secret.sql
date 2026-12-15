-- The first dump password, from Vault's db-backup-dump (ADR 0013), kept in
-- the password manager too, for restores. Letters and digits only.
insert into db_backup.backup_secret (password) values ('{{BACKUP_DUMP_PASSWORD}}')
