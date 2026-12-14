-- The backup's profile (ADR 0009, ADR 0010): its scheduler job, and Data
-- Pump's master and worker, take 3 sessions for about 85 s a night. They're
-- borrowed from the services' unused share; the job checks there's room first.
create profile db_backup limit
  sessions_per_user 3;
