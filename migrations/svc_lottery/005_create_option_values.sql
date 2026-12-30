-- An option's multipliers and their odds: each one's weight, of the sum of
-- the weights in play. conditional is Y for one in play only at an advertised
-- jackpot up to its option's ten_x_max_cents (Power Play's 10X).
create table option_values (
  version_id  number(9) not null,
  option_id   varchar2(32 char) not null,
  multiplier  number(3) not null constraint option_values_multiplier_range check (multiplier >= 1),
  weight      number(9) not null constraint option_values_weight_range check (weight > 0),
  conditional varchar2(1 char) not null
                constraint option_values_conditional_flag check (conditional in ('Y', 'N')),
  constraint option_values_pk primary key (version_id, option_id, multiplier),
  constraint option_values_option foreign key (version_id, option_id) references options
);
