-- The dump password, for the job (ADR 0009). The newest row encrypts each
-- night's dump; older rows stay as long as their dumps (a year, for the
-- monthly ones), for restores. ADMIN can read it, as it can the data itself.
create table db_backup.backup_secret (
  created  timestamp with time zone default systimestamp not null,
  password varchar2(128) not null
);
