-- 008's SELECT goes: 024's READ covers what the service does. If it is
-- already gone (ORA-01927), the file has nothing to do, so it applies again
-- cleanly, as svc_whoami/005 says. Any other error fails it. One revoke a
-- file: a REVOKE names one table, and a block holds at most one DDL
-- statement (ADR 0003).
declare
  not_granted exception;
  pragma exception_init(not_granted, -1927);
begin
  execute immediate 'revoke select on games from svc_lottery_app';
exception
  when not_granted then
    null;
end;
