-- 003's schema privileges go, one a file (#224): 004's object grant covers
-- what the service does. If the privilege is already gone (ORA-25709), the
-- file has nothing to do, so it applies again cleanly: after a restore in
-- place from a dump taken before it, which brings back this schema's older
-- migration history (ADR 0009), or after a run stopped between the revoke
-- and its record. Any other error fails the file. One privilege a file: a
-- revoke naming several fails whole if any is gone, revoking none, and a
-- block holds at most one DDL statement (ADR 0003).
declare
  not_granted exception;
  pragma exception_init(not_granted, -25709);
begin
  execute immediate 'revoke select any table on schema svc_whoami from svc_whoami_app';
exception
  when not_granted then
    null;
end;
