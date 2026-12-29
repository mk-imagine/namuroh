-- A game's rules from one draw on, until its next version's first draw (ADR
-- 0025, section 1), so a past draw is read under the rules then in force.
-- Money is in cents, here and in every table: 15 digits hold any amount and
-- stay within 2^53, which JSON's numbers count exactly (ADR 0008, rule 6).
-- Dates are days, with no time.
--   white_max, special_max   the matrix: 5 whites of 1 to white_max, and one
--                            special number of 1 to special_max
--   draw_days                Y or N for each day of the week, Monday first:
--                            YNYNNYN is Monday, Wednesday and Saturday.
--                            first_draw falls on one of them, counted
--                            from 2000-01-03, a Monday: to_char's day of
--                            the week depends on the session's settings
--   annuity_payments         how many yearly payments, each
--   annuity_rise_pct         this percent above the one before,
--   annuity_round            rounded down to this many dollars
--   source, read_on          the document, its issuer and its address, and
--                            the day it was read
-- rule_versions_bounds is unique because version_id already is. It's there
-- for later tables of draws and tickets to reference: a row that carries
-- these columns can check its own numbers and date against its version's.
create table rule_versions (
  version_id       number(9) constraint rule_versions_pk primary key,
  game_id          varchar2(32 char) not null constraint rule_versions_game references games,
  first_draw       date not null
                     constraint rule_versions_first_draw_whole_day check (first_draw = trunc(first_draw)),
  price_cents      number(15) not null constraint rule_versions_price_range check (price_cents > 0),
  white_max        number(3) not null constraint rule_versions_white_max_range check (white_max >= 5),
  special_max      number(3) not null constraint rule_versions_special_max_range check (special_max >= 1),
  draw_days        varchar2(7 char) not null
                     constraint rule_versions_draw_days_shape check (regexp_like(draw_days, '^[YN]{7}$')),
  annuity_payments number(3) not null constraint rule_versions_payments_range check (annuity_payments >= 1),
  annuity_rise_pct number(5, 2) not null constraint rule_versions_rise_range check (annuity_rise_pct >= 0),
  annuity_round    number(9) not null constraint rule_versions_round_range check (annuity_round >= 1),
  source           varchar2(1000 char) not null,
  read_on          date not null constraint rule_versions_read_on_whole_day check (read_on = trunc(read_on)),
  constraint rule_versions_first_draw_day
    check (substr(draw_days, mod(first_draw - date '2000-01-03', 7) + 1, 1) = 'Y'),
  constraint rule_versions_game_first_draw unique (game_id, first_draw),
  constraint rule_versions_bounds
    unique (version_id, game_id, white_max, special_max, first_draw, draw_days)
);
