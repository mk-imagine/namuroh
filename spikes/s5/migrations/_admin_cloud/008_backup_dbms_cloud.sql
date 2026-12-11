-- S5, Autonomous Database only: the backup job copies its file to Object
-- Storage with DBMS_CLOUD, which isn't granted to PUBLIC there.
grant execute on dbms_cloud to db_backup;
