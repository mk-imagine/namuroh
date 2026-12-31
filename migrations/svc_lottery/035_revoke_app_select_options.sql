-- As 032: 011's SELECT goes, and 027's READ stays.
declare
  not_granted exception;
  pragma exception_init(not_granted, -1927);
begin
  execute immediate 'revoke select on options from svc_lottery_app';
exception
  when not_granted then
    null;
end;
