-- 2027's federal income tax, single and joint: the standard deductions and
-- the brackets (ADR 0025, section 1). One block, so the year lands whole or
-- not at all.
--
-- The source, read 2026-12-31: Rev. Proc. 2026-35 of the Internal Revenue
-- Service. The brackets are its section 3.01's, Table 1 (joint returns) and
-- Table 3 (unmarried individuals); the deductions, its section 3.15(1)'s.
begin
  insert into tax_years (tax_year, filing, standard_cents, source, read_on) values
    (2027, 'single', 1660000,
     'Rev. Proc. 2026-35, sections 3.01 and 3.15, Internal Revenue Service: https://www.irs.gov/pub/irs-drop/rp-26-35.pdf',
     date '2026-12-31'),
    (2027, 'joint', 3320000,
     'Rev. Proc. 2026-35, sections 3.01 and 3.15, Internal Revenue Service: https://www.irs.gov/pub/irs-drop/rp-26-35.pdf',
     date '2026-12-31');
  insert into tax_brackets (tax_year, filing, lower_cents, rate_pct) values
    (2027, 'single', 0, 10),
    (2027, 'single', 1280000, 12),
    (2027, 'single', 5202500, 22),
    (2027, 'single', 10912500, 24),
    (2027, 'single', 20832500, 32),
    (2027, 'single', 26455000, 35),
    (2027, 'single', 66137500, 37),
    (2027, 'joint', 0, 10),
    (2027, 'joint', 2560000, 12),
    (2027, 'joint', 10405000, 22),
    (2027, 'joint', 21825000, 24),
    (2027, 'joint', 41665000, 32),
    (2027, 'joint', 52910000, 35),
    (2027, 'joint', 79365000, 37);
end;
