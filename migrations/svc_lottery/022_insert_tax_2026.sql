-- 2026's federal income tax, single and joint: the standard deductions and
-- the brackets (ADR 0025, section 1). One block, so the year lands whole or
-- not at all.
--
-- The source, read 2026-12-30: Rev. Proc. 2025-32 of the Internal Revenue
-- Service. The brackets are its section 4.01's, Table 1 (joint returns) and
-- Table 3 (unmarried individuals); the deductions, its section 4.14(1)'s.
begin
  insert into tax_years (tax_year, filing, standard_cents, source, read_on) values
    (2026, 'single', 1610000,
     'Rev. Proc. 2025-32, sections 4.01 and 4.14, Internal Revenue Service: https://www.irs.gov/pub/irs-drop/rp-25-32.pdf',
     date '2026-12-30'),
    (2026, 'joint', 3220000,
     'Rev. Proc. 2025-32, sections 4.01 and 4.14, Internal Revenue Service: https://www.irs.gov/pub/irs-drop/rp-25-32.pdf',
     date '2026-12-30');
  insert into tax_brackets (tax_year, filing, lower_cents, rate_pct) values
    (2026, 'single', 0, 10),
    (2026, 'single', 1240000, 12),
    (2026, 'single', 5040000, 22),
    (2026, 'single', 10570000, 24),
    (2026, 'single', 20177500, 32),
    (2026, 'single', 25622500, 35),
    (2026, 'single', 64060000, 37),
    (2026, 'joint', 0, 10),
    (2026, 'joint', 2480000, 12),
    (2026, 'joint', 10080000, 22),
    (2026, 'joint', 21140000, 24),
    (2026, 'joint', 40355000, 32),
    (2026, 'joint', 51245000, 35),
    (2026, 'joint', 76870000, 37);
end;
