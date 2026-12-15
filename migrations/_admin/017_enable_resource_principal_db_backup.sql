-- The database's resource principal, for ADMIN and db_backup (ADR 0009): the
-- job uploads with OCI$RESOURCE_PRINCIPAL, with no stored secret. Autonomous
-- Database only; on Oracle Free this does nothing.
declare
  n pls_integer;
begin
  select count(*) into n from all_objects where object_name = 'DBMS_CLOUD_ADMIN';
  if n > 0 then
    execute immediate 'begin dbms_cloud_admin.enable_resource_principal(); end;';
    execute immediate 'begin dbms_cloud_admin.enable_resource_principal(username => ''DB_BACKUP''); end;';
  end if;
end;
