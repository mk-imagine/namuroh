"""A jackpot paid as yearly payments, against its cash (ADR 0025, section 3).
The advertised jackpot is the payments' sum: each is a set percent above the
one before, rounded down, and what the rounding leaves is added to the first.
Pure functions; rates are in percent a year."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache

from .rules import Version
from .tax import Taxes

EQUAL_RATE_MAX = 30.0       # percent: the rate at which both are equal is looked for from 0 to this
EQUAL_RATE_WITHIN = 1e-9    # percent


@dataclass(frozen=True)
class Payment:
    number: int      # 1 is paid with the prize, each later one a year after the one before
    gross: int
    tax: float
    net: float


@dataclass(frozen=True)
class Payout:
    """What one winner gets, either way."""

    winners: int
    share: int                    # of the advertised jackpot: the payments' sum
    payments: tuple[Payment, ...]
    present_value: float          # the payments', at the rate, before tax
    net_present_value: float      # and after it
    cash: float                   # the winner's share of the cash value
    cash_tax: float
    cash_net: float
    equal_rate: float | None      # None for a computed cash value, or outside 0 to 30%
    tax_year: int                 # whose brackets were used, for every payment


@lru_cache(maxsize=32)
def _parts(payments: int, rise_percent: float) -> tuple[tuple[int, ...], int]:
    """Each payment's part of the jackpot, and the parts' sum, in whole
    numbers: a float just under a multiple of $1,000 would lose $1,000. The
    percent is read as it's written, so 5.1 is 5.1 and not its nearest float."""
    growth = 1 + Fraction(str(rise_percent)) / 100
    n, d = growth.numerator, growth.denominator
    parts = tuple(n**k * d ** (payments - 1 - k) for k in range(payments))
    return parts, sum(parts)


def payments(version: Version, amount: int) -> list[int]:
    """An advertised amount as its version's payments. They add up to it."""
    parts, whole = _parts(version.annuity_payments, version.annuity_rise_percent)
    step = version.annuity_round
    paid = [amount * part // (whole * step) * step for part in parts]
    paid[0] += amount - sum(paid)
    return paid


def present_value(paid: Sequence[float], rate_percent: float) -> float:
    """Yearly payments' worth today, the first being paid today."""
    year = 1 / (1 + rate_percent / 100)
    value = 0.0
    for payment in reversed(paid):
        value = value * year + payment
    return value


def cash_value(version: Version, jackpot: int, rate_percent: float) -> float:
    """The cash value when none is given: the payments' present value."""
    return present_value(payments(version, jackpot), rate_percent)


def equal_rate(paid: Sequence[float], cash: float) -> float | None:
    """The rate at which the payments are worth the cash today, or None when
    it isn't within 0 to 30%. A higher rate always makes them worth less, so
    bisection finds it."""
    low, high = 0.0, EQUAL_RATE_MAX
    if present_value(paid, low) < cash or present_value(paid, high) > cash:
        return None
    while high - low > EQUAL_RATE_WITHIN:
        middle = (low + high) / 2
        if present_value(paid, middle) > cash:
            low = middle
        else:
            high = middle
    return high


def payout(version: Version, taxes: Taxes, jackpot: int, cash: float | None, rate_percent: float,
           winners: int = 1) -> Payout:
    """The jackpot shared equally, as payments and as cash, each taxed in the
    year it's paid, with the same other income and brackets every year. The
    cash, given or computed, is the whole jackpot's. A computed one is the
    payments' worth at the rate, so an equal rate would only give that rate
    back."""
    share = jackpot // winners
    paid = [Payment(number, gross, taxes.on(gross), taxes.net(gross))
            for number, gross in enumerate(payments(version, share), 1)]
    cash_share = (cash_value(version, jackpot, rate_percent) if cash is None else cash) / winners
    net = [p.net for p in paid]
    cash_net = taxes.net(cash_share)
    return Payout(
        winners=winners, share=share, payments=tuple(paid),
        present_value=present_value([p.gross for p in paid], rate_percent),
        net_present_value=present_value(net, rate_percent),
        cash=cash_share, cash_tax=taxes.on(cash_share), cash_net=cash_net,
        equal_rate=None if cash is None else equal_rate(net, cash_net), tax_year=taxes.year.tax_year)
