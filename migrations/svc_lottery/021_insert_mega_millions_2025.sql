-- Mega Millions from the draw of April 8, 2025: $5 a play, with a multiplier
-- of its own, assigned when it's bought (ADR 0025, section 1). One block, as
-- 018.
--
-- The sources, read 2026-12-30, their addresses in the row's source:
-- - the "Mega Millions Group (M2G2) Rules" of the Multi-State Lottery
--   Association (MUSL), effective April 5, 2025, in Kentucky's copy: the
--   matrix and price (Rule 35), the prizes (Rule 37), the multiplier and its
--   odds (Rule 38), and 30 payments (Rule 30.1(e));
-- - the Virginia Lottery's Director's Order 87 (2026): the draw days, and the
--   multiplier's odds again;
-- - the Washington State Lottery's rules, WSR 25-03-131, effective April 5,
--   2025: the payments' rise of 5% and their rounding to $1,000 (WAC
--   315-38-020), which the group's rules now leave to a procedure of their
--   own.
begin
  insert into rule_versions (version_id, game_id, first_draw, price_cents, white_max, special_max, draw_days,
                             annuity_payments, annuity_rise_pct, annuity_round, source, read_on)
  values (4, 'mega-millions', date '2025-04-08', 500, 70, 24, 'NYNNYNN', 30, 5, 1000,
          'Mega Millions Group (M2G2) Rules, Multi-State Lottery Association. Effective April 5, 2025: '
          || 'https://www.kylottery.com/export/kylmod/galleries/documents/KYLottery_terms/Mega-Millions-Amended-Rules-eff.-4.5.25-WEB.pdf (Kentucky''s copy). '
          || 'Director''s Order 87 (2026), Virginia Lottery: '
          || 'https://cdnprodpaasmedia-valottery-com.azureedge.net/-/media/images/game-rules/2026/mega-millions-87-2026.pdf?rev=8899e38786d7433ea86fe065240b61b5. '
          || 'WSR 25-03-131, Washington State Lottery: https://lawfilesext.leg.wa.gov/law/wsrpdf/2025/03/25-03-131.pdf',
          date '2026-12-30');
  insert into tiers (version_id, white, special, rank, prize_cents) values
    (4, 5, 1, 1, null),
    (4, 5, 0, 2, 100000000),
    (4, 4, 1, 3, 1000000),
    (4, 4, 0, 4, 50000),
    (4, 3, 1, 5, 20000),
    (4, 3, 0, 6, 1000),
    (4, 2, 1, 7, 1000),
    (4, 1, 1, 8, 700),
    (4, 0, 1, 9, 500);
  insert into options (version_id, option_id, price_cents, drawn, match5_cents, ten_x_max_cents)
  values (4, 'multiplier', 0, 'N', null, null);
  insert into option_values (version_id, option_id, multiplier, weight, conditional) values
    (4, 'multiplier', 2, 15, 'N'),
    (4, 'multiplier', 3, 10, 'N'),
    (4, 'multiplier', 4, 4, 'N'),
    (4, 'multiplier', 5, 2, 'N'),
    (4, 'multiplier', 10, 1, 'N');
end;
