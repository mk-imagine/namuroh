-- S5: Data Pump keeps each job's state in a table in the user's own schema,
-- so the backup user needs to create one, with room for it.
grant create table to db_backup;
alter user db_backup default tablespace {{DATA_TS}} quota 100m on {{DATA_TS}};
