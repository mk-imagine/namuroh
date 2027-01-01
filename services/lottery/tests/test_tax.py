"""Federal tax on a prize (ADR 0025, section 3), at the newest year's
brackets, against a separate exact sum over the brackets."""

from dataclasses import replace
from fractions import Fraction

import figures
import pytest

from lottery import tax


def exact(filing: str, income: int) -> Fraction:
    """A year's tax, each bracket's slice at its own rate."""
    taxable = max(0, income - figures.STANDARD[filing])
    starts = figures.STARTS[filing]
    ends = (*starts[1:], max(taxable, starts[-1]))
    return sum((Fraction(max(0, min(taxable, end) - start) * rate, 100)
                for start, end, rate in zip(starts, ends, figures.RATES, strict=True)), Fraction(0))


@pytest.mark.parametrize("filing, below_the_top", [("single", 199_237.75), ("joint", 213_290.50)])
def test_the_tax_below_the_top_bracket(filing: str, below_the_top: float) -> None:
    """As Rev. Proc. 2026-35 prints it, beside its last bracket."""
    top = figures.STANDARD[filing] + figures.STARTS[filing][-1]
    assert figures.taxes(filing).owed(top) == pytest.approx(below_the_top, abs=1e-6)
    assert figures.taxes(filing).owed(top + 1_000_000) == pytest.approx(below_the_top + 370_000, abs=1e-6)


@pytest.mark.parametrize("filing", ["single", "joint"])
@pytest.mark.parametrize("income", [0, 16_600, 60_000, 250_000, 677_975, 10_000_000])
@pytest.mark.parametrize("prize", [4, 100, 50_000, 1_000_000, 451_550_961, 10_000_000_000])
def test_a_prize_is_taxed_on_top_of_the_other_income(filing: str, income: int, prize: int) -> None:
    taxes = figures.taxes(filing, income)
    added = float(exact(filing, income + prize) - exact(filing, income))
    assert taxes.on(prize) == pytest.approx(added, rel=1e-12, abs=1e-6)
    assert taxes.net(prize) == pytest.approx(prize - added, rel=1e-12, abs=1e-6)


@pytest.mark.parametrize("filing", ["single", "joint"])
def test_it_rises_with_no_jump_at_each_bracket(filing: str) -> None:
    taxes = figures.taxes(filing)
    before = 0
    for start, rate in zip(figures.STARTS[filing], figures.RATES, strict=True):
        edge = figures.STANDARD[filing] + start
        assert taxes.owed(edge) - taxes.owed(edge - 1) == pytest.approx(before / 100, abs=1e-6)
        assert taxes.owed(edge + 1) - taxes.owed(edge) == pytest.approx(rate / 100, abs=1e-6)
        before = rate


def test_it_never_falls_and_takes_less_than_the_top_rate() -> None:
    taxes = figures.taxes(income=30_000)
    prizes = [round(1.1**i) for i in range(240)]   # to over $8 billion
    owed = [taxes.on(p) for p in prizes]
    assert owed == sorted(owed)
    assert all(0 <= t < 0.37 * p for t, p in zip(owed, prizes, strict=True))


def test_a_small_prize_with_no_other_income_is_under_the_deduction() -> None:
    assert figures.taxes().on(16_600) == 0
    assert figures.taxes().on(16_601) == pytest.approx(0.10)
    assert figures.taxes(income=1_000_000).on(4) == pytest.approx(1.48)


def test_the_newest_year_of_the_filing_status_is_used() -> None:
    single = tax.newest(figures.RULES.tax_years, "single")
    later = replace(single, tax_year=figures.YEAR + 1, standard=17_000)
    for years in ([single, later], [later, single]):
        assert tax.newest(years, "single") is later
    assert tax.newest([*figures.RULES.tax_years, later], "joint").standard == 33_200
    with pytest.raises(LookupError):
        tax.newest([single], "joint")
