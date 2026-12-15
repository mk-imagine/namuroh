-- The nightly job (ADR 0009): 3:30 am Pacific, as db_backup. America/
-- Los_Angeles, so the hour holds across daylight saving. BACKUP_BUCKET_URI
-- is the bucket's https://objectstorage.<region>.oraclecloud.com/n/<ns>/b/
-- <bucket>/o/ (infra's output backup_bucket_uri), or none on Oracle Free;
-- BACKUP_JOB_ENABLED is TRUE in production and FALSE locally.
begin
  dbms_scheduler.create_job(
    job_name        => 'DB_BACKUP.NIGHTLY',
    job_type        => 'PLSQL_BLOCK',
    job_action      => q'[begin db_backup.nightly_backup(p_bucket_uri => '{{BACKUP_BUCKET_URI}}'); end;]',
    start_date      => to_timestamp_tz('2026-12-15 03:30:00 America/Los_Angeles', 'YYYY-MM-DD HH24:MI:SS TZR'),
    repeat_interval => 'FREQ=DAILY;BYHOUR=3;BYMINUTE=30;BYSECOND=0',
    enabled         => {{BACKUP_JOB_ENABLED}},
    comments        => 'namuroh''s nightly backup (ADR 0009)');
end;
