-- What a version offers beside the play: Power Play, the Megaplier, or Mega
-- Millions' multiplier, which the price includes from 2025.
--   price_cents       0 when the play's price includes it
--   drawn             Y when one multiplier is drawn for the whole draw, N
--                     when each play is assigned its own
--   match5_cents      what Match 5 pays at any multiplier; absent when it's
--                     multiplied as the other prizes are
--   ten_x_max_cents   the largest advertised jackpot with the 10X in play;
--                     absent when no multiplier depends on the jackpot
create table options (
  version_id      number(9) not null constraint options_version references rule_versions,
  option_id       varchar2(32 char) not null
                    constraint options_option_id_shape
                      check (regexp_like(option_id, '^[a-z0-9-]{1,32}$') and instr(option_id, chr(10)) = 0),
  price_cents     number(15) not null constraint options_price_range check (price_cents >= 0),
  drawn           varchar2(1 char) not null constraint options_drawn_flag check (drawn in ('Y', 'N')),
  match5_cents    number(15)
                    constraint options_match5_range check (match5_cents is null or match5_cents > 0),
  ten_x_max_cents number(15)
                    constraint options_ten_x_max_range check (ten_x_max_cents is null or ten_x_max_cents > 0),
  constraint options_pk primary key (version_id, option_id)
);
