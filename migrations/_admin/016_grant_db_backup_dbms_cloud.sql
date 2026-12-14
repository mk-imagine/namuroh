-- Uploads to Object Storage (ADR 0009). DBMS_CLOUD exists only on Autonomous
-- Database; on Oracle Free (CI, the local stack) this does nothing.
declare
  n pls_integer;
begin
  select count(*) into n from all_objects where object_name = 'DBMS_CLOUD';
  if n > 0 then
    execute immediate 'grant execute on dbms_cloud to db_backup';
  end if;
end;
