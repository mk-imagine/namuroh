-- S5, Autonomous Database only: the database's resource principal, so the
-- backup job reaches Object Storage with no stored secret. OCI's side is the
-- dynamic group namuroh-dev-db (this database's OCID) and the policy
-- namuroh-dev-db-backups (inspect, read and create objects in the bucket
-- namuroh-dev-backups; no delete). ADMIN enables it for itself first.
begin
  dbms_cloud_admin.enable_resource_principal();
  dbms_cloud_admin.enable_resource_principal(username => 'DB_BACKUP');
end;
/
