-- whoami's runtime user (ADR 0002): what the service signs in as. It owns
-- nothing; svc_whoami grants it read and write on its tables.
create user svc_whoami_app identified by "{{SVC_WHOAMI_APP_PASSWORD}}"
  profile svc_app_2;
