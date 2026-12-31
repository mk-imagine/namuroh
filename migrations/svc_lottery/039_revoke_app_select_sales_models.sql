-- As 032: 016's SELECT goes, and 031's READ stays.
declare
  not_granted exception;
  pragma exception_init(not_granted, -1927);
begin
  execute immediate 'revoke select on sales_models from svc_lottery_app';
exception
  when not_granted then
    null;
end;
