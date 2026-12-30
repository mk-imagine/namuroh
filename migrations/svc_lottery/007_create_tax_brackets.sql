-- A year's tax brackets for one filing status: each rate, and the taxable
-- income it starts at, 0 for the first. A bracket ends where the next starts.
create table tax_brackets (
  tax_year    number(4) not null,
  filing      varchar2(6 char) not null,
  lower_cents number(15) not null constraint tax_brackets_lower_range check (lower_cents >= 0),
  rate_pct    number(5, 2) not null
                constraint tax_brackets_rate_range check (rate_pct > 0 and rate_pct <= 100),
  constraint tax_brackets_pk primary key (tax_year, filing, lower_cents),
  constraint tax_brackets_tax_year foreign key (tax_year, filing) references tax_years
);
