-- One row a run of the backup job: when, which dump, and how it ended
-- (done, retry: why, or failed: why), for whoever looks inside.
create table db_backup.backup_log (
  started  timestamp with time zone default systimestamp not null,
  finished timestamp with time zone,
  name     varchar2(100),
  outcome  varchar2(4000)
);
