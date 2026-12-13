-- whoami's schema owner (ADR 0002): only the migration runner signs in as it.
create user svc_whoami identified by "{{SVC_WHOAMI_PASSWORD}}"
  default tablespace {{DATA_TS}}
  quota unlimited on {{DATA_TS}}
  profile svc_owner;
