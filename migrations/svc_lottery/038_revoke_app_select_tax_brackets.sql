-- As 032: 014's SELECT goes, and 030's READ stays.
declare
  not_granted exception;
  pragma exception_init(not_granted, -1927);
begin
  execute immediate 'revoke select on tax_brackets from svc_lottery_app';
exception
  when not_granted then
    null;
end;
