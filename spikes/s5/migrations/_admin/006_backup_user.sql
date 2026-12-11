-- S5: a user that only takes backups. It exports every schema through the
-- Data Pump role and runs as a scheduled job in the database, so no admin
-- password sits in a job or on a VM. The role differs: DATAPUMP_EXP_FULL_DATABASE
-- locally; on Autonomous Database, ADMIN can grant only DATAPUMP_CLOUD_EXP.
create user db_backup identified by "{{DB_BACKUP_PASSWORD}}";
grant create session, create job, create procedure to db_backup;
grant {{DATAPUMP_EXP_ROLE}} to db_backup;
grant read, write on directory data_pump_dir to db_backup;
