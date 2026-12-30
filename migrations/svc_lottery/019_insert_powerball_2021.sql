-- Powerball from the draw of August 23, 2021, the first on a Monday; nothing
-- else changed (ADR 0025, section 1). One block, as 018.
--
-- The source, read 2026-12-30: the "Powerball Group Rules" of the Multi-State
-- Lottery Association (MUSL), effective June 16, 2022, in Florida's copy and
-- in Ohio's, which adds MUSL's comments. The addresses are in the row's
-- source. The Monday draws and their first date are Rule 35.1(a)'s; the rest
-- is from the rules 018 names.
begin
  insert into rule_versions (version_id, game_id, first_draw, price_cents, white_max, special_max, draw_days,
                             annuity_payments, annuity_rise_pct, annuity_round, source, read_on)
  values (2, 'powerball', date '2021-08-23', 200, 69, 26, 'YNYNNYN', 30, 5, 1000,
          'Powerball Group Rules, Multi-State Lottery Association. Effective June 16, 2022: '
          || 'https://floridalottery.com/content/dam/flalottery-web/files/game-reports/powerball/powerball-musl-game-rules.pdf (Florida''s copy), '
          || 'https://codes.ohio.gov/assets/laws/administrative-code/pdfs/3770/1/9/3770$1-9-955_PH_FF_A_APP1_20240723_0859.pdf (Ohio''s, with comments)',
          date '2026-12-30');
  insert into tiers (version_id, white, special, rank, prize_cents) values
    (2, 5, 1, 1, null),
    (2, 5, 0, 2, 100000000),
    (2, 4, 1, 3, 5000000),
    (2, 4, 0, 4, 10000),
    (2, 3, 1, 5, 10000),
    (2, 3, 0, 6, 700),
    (2, 2, 1, 7, 700),
    (2, 1, 1, 8, 400),
    (2, 0, 1, 9, 400);
  insert into options (version_id, option_id, price_cents, drawn, match5_cents, ten_x_max_cents)
  values (2, 'power-play', 100, 'Y', 200000000, 15000000000);
  insert into option_values (version_id, option_id, multiplier, weight, conditional) values
    (2, 'power-play', 2, 24, 'N'),
    (2, 'power-play', 3, 13, 'N'),
    (2, 'power-play', 4, 3, 'N'),
    (2, 'power-play', 5, 2, 'N'),
    (2, 'power-play', 10, 1, 'Y');
end;
