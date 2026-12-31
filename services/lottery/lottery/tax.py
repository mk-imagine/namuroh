"""Federal income tax on a prize (ADR 0025, section 3): T(x) = tax(I + x) -
tax(I), for a prize x on top of the other income I, where tax() applies a
year's brackets to the income less its standard deduction. Every prize is
taxed this way, the small ones too. No itemized deductions, no alternative
minimum tax, no state tax. Pure functions, in dollars."""

from __future__ import annotations

from collections.abc import Iterable

from .rules import TaxYear


def newest(years: Iterable[TaxYear], filing: str) -> TaxYear:
    """The newest year entered for a filing status: the one in use, whatever
    today's date is, until the next year's tables are entered."""
    found = [y for y in years if y.filing == filing]
    if not found:
        raise LookupError(f"no tax year is entered for {filing}")
    return max(found, key=lambda y: y.tax_year)


class Taxes:
    """One person's tax: a year's table, and the other income of the year."""

    def __init__(self, year: TaxYear, other_income: int) -> None:
        self.year = year
        self.other_income = other_income
        # Each bracket with the tax owed at its start, the highest first: a
        # jackpot's share is nearly always in it, and a curve asks thousands
        # of times.
        steps: list[tuple[float, float, float]] = []
        owed = 0.0
        for i, bracket in enumerate(year.brackets):
            if i:
                below = year.brackets[i - 1]
                owed += (bracket.lower - below.lower) * below.rate_percent / 100
            steps.append((bracket.lower, bracket.rate_percent / 100, owed))
        self._steps = tuple(reversed(steps))
        self._without = self.owed(other_income)

    def owed(self, income: float) -> float:
        """tax(): a whole year's tax on an income."""
        taxable = income - self.year.standard
        for lower, rate, below in self._steps:
            if taxable > lower:
                return below + (taxable - lower) * rate
        return 0.0

    def on(self, prize: float) -> float:
        """T(x): the tax that a prize adds."""
        return self.owed(self.other_income + prize) - self._without

    def net(self, prize: float) -> float:
        """What's left of a prize."""
        return prize - self.on(prize)
