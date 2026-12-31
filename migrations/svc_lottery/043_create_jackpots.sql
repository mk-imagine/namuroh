-- Each draw's advertised jackpot and its cash value, as the source last gave
-- them before the draw (ADR 0025, section 5). The coming draw's row is the
-- current jackpot; the earlier ones stay, as the jackpots' history.
--   closes_ms    when California stops selling tickets for the draw: after it,
--                this is no longer the jackpot a ticket plays for
--   fetched_ms   when it was read: the answers' "as of"
-- The six columns of rule_versions_bounds come with the version, as they will
-- for draws and tickets, so a check can hold the draw's day to its game's
-- days: counted from 2000-01-03, a Monday, as rule_versions does.
-- jackpots_cash_range holds the jackpot above 0 too.
create table jackpots (
  game_id       varchar2(32 char) not null,
  draw_date     date not null constraint jackpots_draw_date_whole_day check (draw_date = trunc(draw_date)),
  version_id    number(9) not null,
  white_max     number(3) not null,
  special_max   number(3) not null,
  first_draw    date not null,
  draw_days     varchar2(7 char) not null,
  jackpot_cents number(15) not null,
  cash_cents    number(15) not null,
  closes_ms     number(15) not null,
  fetched_ms    number(15) not null constraint jackpots_fetched_range check (fetched_ms > 0),
  constraint jackpots_pk primary key (game_id, draw_date),
  constraint jackpots_version foreign key (version_id, game_id, white_max, special_max, first_draw, draw_days)
    references rule_versions (version_id, game_id, white_max, special_max, first_draw, draw_days),
  constraint jackpots_cash_range check (cash_cents > 0 and cash_cents <= jackpot_cents),
  constraint jackpots_read_before_close check (fetched_ms < closes_ms),
  constraint jackpots_after_first_draw check (draw_date >= first_draw),
  constraint jackpots_draw_day check (substr(draw_days, mod(draw_date - date '2000-01-03', 7) + 1, 1) = 'Y')
);
