-- As 032: 009's SELECT goes, and 025's READ stays.
declare
  not_granted exception;
  pragma exception_init(not_granted, -1927);
begin
  execute immediate 'revoke select on rule_versions from svc_lottery_app';
exception
  when not_granted then
    null;
end;
