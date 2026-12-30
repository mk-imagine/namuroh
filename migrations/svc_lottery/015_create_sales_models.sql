-- A version's estimated sales: how many tickets a draw sells at a jackpot
-- (ADR 0025, section 3). No official source gives them, so the numbers are
-- fitted by hand, once a year, to an unofficial site's published sales
-- (spikes/lottery-sales). For an advertised jackpot of A billion dollars:
--   tickets = base_tickets * e^(growth * A)
-- The newest fitted_to is the one in use; a version may have none. Beside
-- the rules and the tax figures, the schema's eighth table.
--   fitted_from, fitted_to   the first and the last draw it was fitted to,
--   draws                    and how many
--   low_factor, high_factor  8 of those draws in 10 sold between these two
--                            multiples of the estimate
--   largest_jackpot_cents    the largest jackpot among them: past it, the
--                            estimate goes on beyond its data
--   source, read_on          the site and its pages, and the day they were
--                            read, so no earlier than the last draw
create table sales_models (
  version_id            number(9) not null constraint sales_models_version references rule_versions,
  fitted_to             date not null
                          constraint sales_models_fitted_to_whole_day check (fitted_to = trunc(fitted_to)),
  fitted_from           date not null
                          constraint sales_models_fitted_from_whole_day check (fitted_from = trunc(fitted_from)),
  draws                 number(9) not null constraint sales_models_draws_range check (draws > 0),
  base_tickets          number(15) not null constraint sales_models_base_range check (base_tickets > 0),
  growth                number(5, 3) not null constraint sales_models_growth_range check (growth > 0),
  low_factor            number(4, 2) not null
                          constraint sales_models_low_range check (low_factor > 0 and low_factor <= 1),
  high_factor           number(4, 2) not null constraint sales_models_high_range check (high_factor >= 1),
  largest_jackpot_cents number(15) not null
                          constraint sales_models_largest_range check (largest_jackpot_cents > 0),
  source                varchar2(1000 char) not null,
  read_on               date not null constraint sales_models_read_on_whole_day check (read_on = trunc(read_on)),
  constraint sales_models_pk primary key (version_id, fitted_to),
  constraint sales_models_fitted_order check (fitted_from <= fitted_to),
  constraint sales_models_read_after check (fitted_to <= read_on)
);
