-- 003's schema privilege goes (#224): 005's object grant covers the reads.
-- If it is already gone (ORA-25709), the file has nothing to do, so it
-- applies again cleanly, as svc_whoami/005 says. Any other error fails it.
declare
  not_granted exception;
  pragma exception_init(not_granted, -25709);
begin
  execute immediate 'revoke select any table on schema svc_pages from svc_pages_app';
exception
  when not_granted then
    null;
end;
