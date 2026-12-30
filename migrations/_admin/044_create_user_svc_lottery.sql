-- The lottery calculator's schema owner (ADR 0002, Stage 4): only the
-- migration runner signs in as it.
create user svc_lottery identified by "{{SVC_LOTTERY_PASSWORD}}"
  default tablespace {{DATA_TS}}
  quota unlimited on {{DATA_TS}}
  profile svc_owner;
