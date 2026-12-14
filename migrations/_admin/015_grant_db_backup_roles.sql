-- Data Pump's export role: DATAPUMP_CLOUD_EXP on Autonomous Database, where
-- ADMIN can't grant the full one (ADR 0009); DATAPUMP_EXP_FULL_DATABASE on
-- Oracle Free (CI, the local stack), where the cloud role isn't enough
-- (ORA-39006). The catalog roles carry what the job checks first: the session
-- count (v$session, v$parameter) and the migrations' run lock (DBMS_LOCK),
-- which SYSTEM can't grant directly. The export role already includes
-- SELECT ANY TABLE and EXECUTE ANY PROCEDURE, so "backup-only" was never
-- narrow (ADR 0009), and nobody signs in as db_backup. Roles are on in its
-- job; its procedure reaches what they carry through dynamic SQL, since
-- stored code compiles without roles.
declare
  n pls_integer;
begin
  select count(*) into n from all_objects where object_name = 'DBMS_CLOUD';
  execute immediate 'grant ' || case when n > 0 then 'datapump_cloud_exp' else 'datapump_exp_full_database' end
                    || ', select_catalog_role, execute_catalog_role to db_backup';
end;
