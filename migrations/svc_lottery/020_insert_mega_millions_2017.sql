-- Mega Millions from the draw of October 31, 2017 (ADR 0025, section 1). One
-- block, as 018.
--
-- The source, read 2026-12-30: the "Mega Millions Group (M2G2) Rules" of the
-- Multi-State Lottery Association (MUSL), effective April 21, 2020, in
-- Louisiana's copy. The address is in the row's source.
--   the matrix and price  Rules 35.1 and 35.4, amended for this first draw
--   the draw days         Tuesday and Friday: Rule 19's comment
--   the prizes            Rules 36.3 and 37
--   the Megaplier         Rules B to F: $1 more, one multiplier drawn a draw,
--                         and every set prize multiplied, Match 5 included
--   the annuity           Rule 30.1(e): 30 payments, each 5% above the one
--                         before, rounded down to $1,000
-- Read in rules of 2020, and in force from this draw: the tables of odds,
-- prizes and Megaplier numbers were last amended for it. Rule 30.1(e) was
-- amended for April 2020, but Washington's rules of August 2019 already had
-- the 5% and the $1,000 (WAC 315-38-020, as WSR 25-03-131 shows it:
-- https://lawfilesext.leg.wa.gov/law/wsrpdf/2025/03/25-03-131.pdf).
begin
  insert into rule_versions (version_id, game_id, first_draw, price_cents, white_max, special_max, draw_days,
                             annuity_payments, annuity_rise_pct, annuity_round, source, read_on)
  values (3, 'mega-millions', date '2017-10-31', 200, 70, 25, 'NYNNYNN', 30, 5, 1000,
          'Mega Millions Group (M2G2) Rules, Multi-State Lottery Association. Effective April 21, 2020: '
          || 'https://louisianalottery.com/wp-content/uploads/2023/09/mega-millions-game-directive.pdf (Louisiana''s copy)',
          date '2026-12-30');
  insert into tiers (version_id, white, special, rank, prize_cents) values
    (3, 5, 1, 1, null),
    (3, 5, 0, 2, 100000000),
    (3, 4, 1, 3, 1000000),
    (3, 4, 0, 4, 50000),
    (3, 3, 1, 5, 20000),
    (3, 3, 0, 6, 1000),
    (3, 2, 1, 7, 1000),
    (3, 1, 1, 8, 400),
    (3, 0, 1, 9, 200);
  insert into options (version_id, option_id, price_cents, drawn, match5_cents, ten_x_max_cents)
  values (3, 'megaplier', 100, 'Y', null, null);
  insert into option_values (version_id, option_id, multiplier, weight, conditional) values
    (3, 'megaplier', 2, 5, 'N'),
    (3, 'megaplier', 3, 6, 'N'),
    (3, 'megaplier', 4, 3, 'N'),
    (3, 'megaplier', 5, 1, 'N');
end;
