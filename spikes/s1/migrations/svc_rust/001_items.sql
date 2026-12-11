create table items (
  id         number generated always as identity primary key,
  note       varchar2(200) not null,
  created_at timestamp default systimestamp not null
);
