-- Federal income tax by year and filing status, single or joint: the
-- standard deduction, and where the year's figures were read. Their brackets
-- are 007's.
create table tax_years (
  tax_year       number(4) not null constraint tax_years_tax_year_range check (tax_year >= 2000),
  filing         varchar2(6 char) not null
                   constraint tax_years_filing_known check (filing in ('single', 'joint')),
  standard_cents number(15) not null constraint tax_years_standard_range check (standard_cents > 0),
  source         varchar2(1000 char) not null,
  read_on        date not null constraint tax_years_read_on_whole_day check (read_on = trunc(read_on)),
  constraint tax_years_pk primary key (tax_year, filing)
);
