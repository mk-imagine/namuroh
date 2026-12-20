-- The spike's schema owner (ADR 0002), as 040 creates quake watch's: only
-- the migration runner signs in as it. Numbered 900 and up so the spike's
-- files, added to a copy of the repository's tree, sort after every file on
-- main.
create user svc_pyspike identified by "{{SVC_PYSPIKE_PASSWORD}}"
  default tablespace {{DATA_TS}}
  quota unlimited on {{DATA_TS}}
  profile svc_owner;
