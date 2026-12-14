-- The nightly backup's owner (ADR 0009). A schema-only account: nobody signs
-- in as it, so it has no password to keep; its job runs as it. Its quota is
-- for Data Pump's state table, kept in its own schema while a job runs.
create user db_backup no authentication
  default tablespace {{DATA_TS}}
  quota 500m on {{DATA_TS}}
  profile db_backup;
