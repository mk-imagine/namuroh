-- Powerball from the draw of October 7, 2015, on Wednesdays and Saturdays
-- (ADR 0025, section 1). One block, so the version lands whole or not at all.
--
-- The source, read 2026-12-30: the "Powerball Group Rules" of the Multi-State
-- Lottery Association (MUSL), effective June 16, 2022, in Florida's copy and
-- in Ohio's, which adds MUSL's comments; and the same rules effective April
-- 22, 2020, in Florida's copy, from before the Monday draws. The addresses
-- are in the row's source.
--   the days, matrix and price  Rule 35.1
--   the prizes                  Rules 36.3 and 37
--   Power Play                  Rules B to F: $1 more, one multiplier drawn a
--                               draw, $2,000,000 for Match 5 at any of them,
--                               and the 10X only when the jackpot first
--                               advertised is $150 million or less
--   the annuity                 Rule 30.1(e): 30 payments, each above the one
--                               before: by 5% from this draw on, by Ohio's
--                               comment there. The rule lets them be rounded
--                               down to $1,000 and names no other step, so
--                               that's the one entered
-- Read in rules later than 2015, and in force from this draw: Power Play's
-- odds were last amended for it (Rule F), and Florida's fact sheet dates the
-- 10X and its $150 million to it
-- (https://files.floridalottery.com/exptkt/POWERBALLFactSheet.pdf).
begin
  insert into rule_versions (version_id, game_id, first_draw, price_cents, white_max, special_max, draw_days,
                             annuity_payments, annuity_rise_pct, annuity_round, source, read_on)
  values (1, 'powerball', date '2015-10-07', 200, 69, 26, 'NNYNNYN', 30, 5, 1000,
          'Powerball Group Rules, Multi-State Lottery Association. Effective June 16, 2022: '
          || 'https://floridalottery.com/content/dam/flalottery-web/files/game-reports/powerball/powerball-musl-game-rules.pdf (Florida''s copy), '
          || 'https://codes.ohio.gov/assets/laws/administrative-code/pdfs/3770/1/9/3770$1-9-955_PH_FF_A_APP1_20240723_0859.pdf (Ohio''s, with comments). '
          || 'Effective April 22, 2020: https://files.floridalottery.com/exptkt/muslPowerballRules.pdf (Florida''s copy)',
          date '2026-12-30');
  insert into tiers (version_id, white, special, rank, prize_cents) values
    (1, 5, 1, 1, null),
    (1, 5, 0, 2, 100000000),
    (1, 4, 1, 3, 5000000),
    (1, 4, 0, 4, 10000),
    (1, 3, 1, 5, 10000),
    (1, 3, 0, 6, 700),
    (1, 2, 1, 7, 700),
    (1, 1, 1, 8, 400),
    (1, 0, 1, 9, 400);
  insert into options (version_id, option_id, price_cents, drawn, match5_cents, ten_x_max_cents)
  values (1, 'power-play', 100, 'Y', 200000000, 15000000000);
  insert into option_values (version_id, option_id, multiplier, weight, conditional) values
    (1, 'power-play', 2, 24, 'N'),
    (1, 'power-play', 3, 13, 'N'),
    (1, 'power-play', 4, 3, 'N'),
    (1, 'power-play', 5, 2, 'N'),
    (1, 'power-play', 10, 1, 'Y');
end;
