"""The figures ADR 0025's own results rest on, for the math's tests: the
federal tax tables and the two sales models, as migrations 022, 023 and 040
enter them, over the fixture rows' rule versions."""

from datetime import date, datetime

import rows

from lottery import rules, tax, value

READ_ON = datetime(2026, 12, 30)
RATES = (10, 12, 22, 24, 32, 35, 37)
# Each year's, in dollars: the source, the standard deductions, and where each
# rate starts.
TAX = {
    2026: ("Rev. Proc. 2025-32", {"single": 16_100, "joint": 32_200}, {
        "single": (0, 12_400, 50_400, 105_700, 201_775, 256_225, 640_600),
        "joint": (0, 24_800, 100_800, 211_400, 403_550, 512_450, 768_700)}),
    2027: ("Rev. Proc. 2026-35", {"single": 16_600, "joint": 33_200}, {
        "single": (0, 12_800, 52_025, 109_125, 208_325, 264_550, 661_375),
        "joint": (0, 25_600, 104_050, 218_250, 416_650, 529_100, 793_650)}),
}
YEAR = max(TAX)
TODAY = f"{YEAR}-01-01"   # the tests' day, so the newest year is the one in use
_, STANDARD, STARTS = TAX[YEAR]

RULES = rules.build(rows.tables(
    tax_years=[(year, filing, dollars * 100, source, READ_ON)
               for year, (source, standard, _) in TAX.items() for filing, dollars in standard.items()],
    tax_brackets=[(year, filing, start * 100, rate) for year, (_, _, rising) in TAX.items()
                  for filing, starts in rising.items() for start, rate in zip(starts, RATES, strict=True)],
    sales_models=[
        (2, datetime(2026, 12, 26), datetime(2025, 1, 1), 310, 7_700_000, 1.766, 0.76, 1.39, 180_000_000_000,
         "LottoReport", READ_ON),
        (4, datetime(2026, 12, 25), datetime(2025, 4, 8), 180, 4_190_000, 1.325, 0.88, 1.17, 98_000_000_000,
         "LottoReport", READ_ON),
    ]))
VERSIONS = {v.version_id: v for v in RULES.versions}
POWERBALL_2015, POWERBALL, MEGA_MILLIONS_2017, MEGA_MILLIONS = (VERSIONS[i] for i in (1, 2, 3, 4))

NO_TAX = tax.Taxes(rules.TaxYear(YEAR, "single", 0, "", date(2026, 12, 30), ()), 0)


def taxes(filing: str = "single", income: int = 0) -> tax.Taxes:
    return tax.Taxes(tax.in_use(RULES.tax_years, filing, YEAR), income)


def play(version: rules.Version = POWERBALL, option: str | None = None, tickets: int | None = None,
         filing: str = "single", income: int = 0, rate: float = 5.0) -> value.Play:
    return value.Play(version, value.chosen(version, option), taxes(filing, income), rate, tickets)
