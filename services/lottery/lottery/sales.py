"""How many tickets a draw sells, estimated from its advertised jackpot (ADR
0025, section 3): base_tickets * e^(growth * the jackpot in billions). A rough
figure, fitted by hand once a year (spikes/lottery-sales), so it's given to
three significant figures, with a low and a high one beside it. Pure
functions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from math import exp

from .rules import SalesModel

MAX_TICKETS = 2_000_000_000    # the contract's own limit on `tickets`
# e^50 tickets are past that limit whatever the model, and e^710 is past a
# float: a mistyped growth must not fail every request.
MAX_EXPONENT = 50.0


@dataclass(frozen=True)
class Estimate:
    tickets: int
    low: int                   # 8 draws in 10 sold between these two
    high: int
    fitted_from: date          # the first and the last draw in the model's data
    fitted_to: date
    fitted_jackpot_max: int    # the largest jackpot in it
    past_data: bool            # whether this jackpot is larger


def _shown(tickets: float) -> int:
    """To three significant figures, and never past the limit."""
    return min(int(float(f"{tickets:.2e}")), MAX_TICKETS)


def estimate(model: SalesModel, jackpot: int) -> Estimate:
    tickets = model.base_tickets * exp(min(model.growth * jackpot / 1e9, MAX_EXPONENT))
    return Estimate(
        tickets=_shown(tickets), low=_shown(tickets * model.low_factor), high=_shown(tickets * model.high_factor),
        fitted_from=model.fitted_from, fitted_to=model.fitted_to, fitted_jackpot_max=model.largest_jackpot,
        past_data=jackpot > model.largest_jackpot)


def last_under_limit(model: SalesModel, low: int, high: int) -> int | None:
    """The largest jackpot in the range whose estimate is under the limit, or
    None when even the smallest one's is at it. The estimate only grows with
    the jackpot, so bisection finds it."""
    if estimate(model, low).tickets >= MAX_TICKETS:
        return None
    if estimate(model, high).tickets < MAX_TICKETS:
        return high
    under, at = low, high
    while at - under > 1:
        middle = (under + at) // 2
        if estimate(model, middle).tickets < MAX_TICKETS:
            under = middle
        else:
            at = middle
    return under
