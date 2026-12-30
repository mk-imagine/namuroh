"""What a play returns on average (ADR 0025, section 3): its set prizes, and
its jackpot shared with the other tickets in the draw, before and after
federal tax; the same as a curve over the jackpot, with the jackpot at which a
play returns its price. Pure functions, in dollars."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from math import exp, expm1
from typing import Literal

from . import annuity, odds, sales
from .rules import Option, Tier, Version
from .tax import Taxes

POISSON_TAIL = 1e-12          # the chance left out of the sum over the other winners
# e^-745 is past a float's smallest, and the sum over the other winners would
# never end. The contract's 2,000,000,000 tickets expect about 7.
MAX_EXPECTED = 700
SCAN_STEPS = 100              # even steps over the curve's range, to find a first crossing
BREAK_EVEN_WITHIN = 100_000   # dollars

TicketsFrom = Literal["given", "estimated", "none"]


class NoSuchOption(ValueError):
    """An option the version doesn't sell."""


@dataclass(frozen=True)
class Amount:
    """An average return, before and after federal tax."""

    before_tax: float
    after_tax: float

    def __add__(self, other: Amount) -> Amount:
        return Amount(self.before_tax + other.before_tax, self.after_tax + other.after_tax)

    def times(self, chance: float) -> Amount:
        return Amount(self.before_tax * chance, self.after_tax * chance)

    def per(self, price: int) -> Amount:
        return Amount(self.before_tax / price, self.after_tax / price)


@dataclass(frozen=True)
class Others:
    """The other tickets in the draw, and how many of them to expect to win."""

    tickets: int
    tickets_from: TicketsFrom         # none: not given, and the version has no sales model
    estimate: sales.Estimate | None   # set when estimated
    other_winners: float
    shared_chance: float              # that the jackpot is shared, if this play wins it


@dataclass(frozen=True)
class TierValue:
    tier: Tier
    chance: float
    value: Amount


@dataclass(frozen=True)
class Play:
    """A play, but for its jackpot."""

    version: Version
    option: Option | None    # chosen() finds it
    taxes: Taxes
    rate_percent: float      # for the cash value, when none is given
    tickets: int | None      # the other tickets in the draw; None to estimate them

    @property
    def price(self) -> int:
        """All that's paid for it, its option included."""
        return self.version.price + (self.option.price if self.option else 0)


@dataclass(frozen=True)
class PlayValue:
    jackpot: int
    cash: float
    price: int
    others: Others
    tiers: tuple[TierValue, ...]    # the set prizes, by rank
    set_prizes: Amount              # their sum
    jackpot_value: Amount           # shared, at its chance
    total: Amount
    per_dollar: Amount
    tax_year: int


@dataclass(frozen=True)
class Point:
    jackpot: int
    cash: float
    others: Others
    per_dollar: Amount


@dataclass(frozen=True)
class Curve:
    price: int
    points: tuple[Point, ...]             # by jackpot
    break_even_before_tax: int | None     # None when no jackpot searched returns the price
    break_even_after_tax: int | None
    fitted_jackpot_max: int | None        # the sales model's; None when none was used
    tax_year: int


def chosen(version: Version, option_id: str | None) -> Option | None:
    """The option a play has: the one bought, or the one that every play's
    price includes (Mega Millions' multiplier, from 2025)."""
    if option_id is None:
        return next((o for o in version.options if o.price == 0), None)
    for option in version.options:
        if option.option_id == option_id:
            return option
    raise NoSuchOption("the version doesn't have the option")


def _ten_x(option: Option | None, jackpot: int) -> bool:
    """Whether the multipliers that depend on the advertised jackpot are in play."""
    return option is not None and option.ten_x_max_jackpot is not None and jackpot <= option.ten_x_max_jackpot


def _outcomes(tier: Tier, prize: int, option: Option | None, ten_x: bool) -> list[tuple[float, int]]:
    """What a tier may pay with the option, each with its chance."""
    if option is None:
        return [(1.0, prize)]
    if option.match5_prize is not None and tier.white == 5 and not tier.special:
        return [(1.0, option.match5_prize)]
    values = [v for v in option.values if ten_x or not v.conditional]
    weights = sum(v.weight for v in values)
    return [(v.weight / weights, prize * v.multiplier) for v in values]


def set_prizes(play: Play, ten_x: bool) -> tuple[TierValue, ...]:
    """Every tier below the jackpot. A play wins one prize at most, so each
    is taxed alone, on top of the other income."""
    v = play.version
    found = []
    for tier in v.tiers:
        if tier.prize is None:
            continue
        chance = float(odds.chance(v.white_max, v.special_max, tier.white, tier.special))
        outcomes = _outcomes(tier, tier.prize, play.option, ten_x)
        found.append(TierValue(tier, chance, Amount(
            chance * sum(q * prize for q, prize in outcomes),
            chance * sum(q * play.taxes.net(prize) for q, prize in outcomes))))
    return tuple(found)


def _sum(tiers: tuple[TierValue, ...]) -> Amount:
    return sum((t.value for t in tiers), Amount(0.0, 0.0))


def others(play: Play, jackpot: int, chance: float) -> Others:
    """The other tickets, given or estimated, for a jackpot won with this chance."""
    tickets, estimate = 0, None
    tickets_from: TicketsFrom = "none"
    if play.tickets is not None:
        tickets, tickets_from = play.tickets, "given"
    elif play.version.sales is not None:
        estimate = sales.estimate(play.version.sales, jackpot)
        tickets, tickets_from = estimate.tickets, "estimated"
    winners = tickets * chance
    # expm1, because 1 - e^(-x) loses its digits where x is small.
    return Others(tickets, tickets_from, estimate, winners, -expm1(-winners))


def winner_counts(expected: float) -> list[float]:
    """The chance of 0, 1, 2, ... other winners, a Poisson count, until what's
    left is under 10^-12."""
    if expected > MAX_EXPECTED:
        raise ValueError("more winners expected than the sum can start from")
    chances = [exp(-expected)]
    left = -expm1(-expected)
    while left >= POISSON_TAIL:
        chances.append(chances[-1] * expected / len(chances))
        left -= chances[-1]
    return chances


def shared(cash: float, drawn: Others, taxes: Taxes) -> Amount:
    """What the jackpot pays this play on average, if it wins: 1/(k + 1) of
    the cash with k other winners. Before tax that has a closed form. Tax
    isn't linear, so after tax it's summed."""
    alone = drawn.other_winners == 0
    before = cash if alone else cash * drawn.shared_chance / drawn.other_winners
    after = sum(p * taxes.net(cash / (k + 1)) for k, p in enumerate(winner_counts(drawn.other_winners)))
    return Amount(before, after)


def _jackpot_chance(version: Version) -> float:
    jackpot = version.tiers[0]
    return float(odds.chance(version.white_max, version.special_max, jackpot.white, jackpot.special))


def value(play: Play, jackpot: int, cash: float | None = None) -> PlayValue:
    """A play's average return at one advertised jackpot. The cash value is
    the payments' present value unless given."""
    if cash is None:
        cash = annuity.cash_value(play.version, jackpot, play.rate_percent)
    chance = _jackpot_chance(play.version)
    drawn = others(play, jackpot, chance)
    tiers = set_prizes(play, _ten_x(play.option, jackpot))
    small, large = _sum(tiers), shared(cash, drawn, play.taxes).times(chance)
    total = small + large
    return PlayValue(
        jackpot, cash, play.price, drawn, tiers, small, large, total, total.per(play.price), play.taxes.year.tax_year)


def _evenly(low: int, high: int, steps: int) -> list[int]:
    return [low + (high - low) * i // steps for i in range(steps + 1)]


def break_even(pays: Callable[[int], bool], low: int, high: int) -> int | None:
    """The first jackpot in the range at which a play returns its price, at
    most $100,000 above the exact one, or None. With estimated sales the
    return can fall again as the jackpot grows, and bisection alone could miss
    the crossing: 100 even steps look for it first. When a play already
    returns its price at the range's start, that start is the answer."""
    before = low
    for here in _evenly(low, high, SCAN_STEPS):
        if pays(here):
            while here - before > BREAK_EVEN_WITHIN:
                middle = (before + here) // 2
                if pays(middle):
                    here = middle
                else:
                    before = middle
            return here
        before = here
    return None


def curve(play: Play, low: int, high: int, points: int) -> Curve:
    """The return over the advertised jackpot, at even steps from low to high,
    each with its own tickets unless they're given. The break-even is looked
    for only where estimated tickets are under their limit: past it the
    jackpot grows and they don't, so a return that reaches the price there
    comes from the limit alone."""
    model = play.version.sales if play.tickets is None else None
    end = high if model is None else sales.last_under_limit(model, low, high)
    chance = _jackpot_chance(play.version)
    small = {ten_x: _sum(set_prizes(play, ten_x)) for ten_x in (False, True)}

    @cache   # both scans, before and after tax, ask for the same jackpots
    def at(jackpot: int) -> Point:
        cash = annuity.cash_value(play.version, jackpot, play.rate_percent)
        drawn = others(play, jackpot, chance)
        total = small[_ten_x(play.option, jackpot)] + shared(cash, drawn, play.taxes).times(chance)
        return Point(jackpot, cash, drawn, total.per(play.price))

    def first(pays: Callable[[int], bool]) -> int | None:
        return None if end is None else break_even(pays, low, end)

    return Curve(
        price=play.price, points=tuple(at(jackpot) for jackpot in _evenly(low, high, points - 1)),
        break_even_before_tax=first(lambda jackpot: at(jackpot).per_dollar.before_tax >= 1),
        break_even_after_tax=first(lambda jackpot: at(jackpot).per_dollar.after_tax >= 1),
        fitted_jackpot_max=None if model is None else model.largest_jackpot, tax_year=play.taxes.year.tax_year)
