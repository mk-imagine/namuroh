-- The estimated sales of the two versions in force, Powerball's of 2021 (2)
-- and Mega Millions' of 2025 (4), as ADR 0025 has them (section 3). The other
-- two have none.
--
-- Fitted by spikes/lottery-sales/fit.py to LottoReport's tables of US sales
-- and jackpots, read 2026-12-29; its README has the fit and its limits.
-- LottoReport is a hobby site that names no source for its figures. Only the
-- numbers fitted to them are entered, the base rounded to three figures.
insert into sales_models (version_id, fitted_from, fitted_to, draws, base_tickets, growth, low_factor, high_factor,
                          largest_jackpot_cents, source, read_on) values
  (2, date '2025-01-01', date '2026-12-26', 310, 7700000, 1.766, 0.76, 1.39, 180000000000,
   'Fitted to the US sales LottoReport lists for each draw: https://www.lottoreport.com/salescomparison.htm (2026), https://www.lottoreport.com/salescomparison25.htm (2025)',
   date '2026-12-29'),
  (4, date '2025-04-08', date '2026-12-25', 180, 4190000, 1.325, 0.88, 1.17, 98000000000,
   'Fitted to the US sales LottoReport lists for each draw: https://www.lottoreport.com/salescomparison.htm (2026), https://www.lottoreport.com/salescomparison25.htm (2025)',
   date '2026-12-29');
