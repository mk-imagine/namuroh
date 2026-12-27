-- As 005: 003's delete on every table in the schema goes (#224).
declare
  not_granted exception;
  pragma exception_init(not_granted, -25709);
begin
  execute immediate 'revoke delete any table on schema svc_whoami from svc_whoami_app';
exception
  when not_granted then
    null;
end;
