"""The estimated ticket sales (ADR 0025, section 3), at the ADR's two models."""

from dataclasses import replace
from datetime import date
from math import e, log, log10

import figures
import pytest

from lottery import sales
from lottery.rules import SalesModel

assert figures.POWERBALL.sales and figures.MEGA_MILLIONS.sales
POWERBALL, MEGA_MILLIONS = figures.POWERBALL.sales, figures.MEGA_MILLIONS.sales


@pytest.mark.parametrize("jackpot, millions", [(500, 19), (1000, 45), (1500, 109), (2000, 263)])
def test_powerballs_tickets(jackpot: int, millions: int) -> None:
    """ADR 0025, Evidence."""
    assert round(sales.estimate(POWERBALL, jackpot * 1_000_000).tickets / 1e6) == millions


@pytest.mark.parametrize("model, base, growth, low, high", [
    (POWERBALL, 7_700_000, 1.766, 0.76, 1.39), (MEGA_MILLIONS, 4_190_000, 1.325, 0.88, 1.17)])
@pytest.mark.parametrize("jackpot", [1_000_000, 20_000_000, 435_000_000, 980_000_000, 2_040_000_000])
def test_three_significant_figures_of_the_formula(
        model: SalesModel, base: int, growth: float, low: float, high: float, jackpot: int) -> None:
    exact = base * e ** (growth * jackpot / 1_000_000_000)
    made = sales.estimate(model, jackpot)
    for shown, formula in ((made.tickets, exact), (made.low, exact * low), (made.high, exact * high)):
        unit = 10 ** (int(log10(formula)) - 2)
        assert shown % unit == 0
        assert abs(shown - formula) <= unit / 2 + 1e-6


def test_never_past_2_billion_tickets() -> None:
    reached = round(log(2_000_000_000 / 7_700_000) / 1.766 * 1e9)   # about $3.15 billion
    assert sales.estimate(POWERBALL, reached - 20_000_000).tickets < 2_000_000_000
    for jackpot in (reached + 1_000_000, 10_000_000_000):
        made = sales.estimate(POWERBALL, jackpot)
        assert made.tickets == made.high == 2_000_000_000
    # Each number stops on its own: the high one first, the low one last.
    made = sales.estimate(POWERBALL, reached)
    assert (made.low, made.high) == (1_520_000_000, 2_000_000_000)


@pytest.mark.parametrize("model, billions", [(POWERBALL, "3.147"), (MEGA_MILLIONS, "4.653")])
def test_the_last_jackpot_under_the_limit(model: SalesModel, billions: str) -> None:
    """ADR 0025: about $3.15 billion for Powerball, $4.65 for Mega Millions.
    Shown to three figures, the estimate is at the limit from 1.995 billion
    tickets."""
    last = sales.last_under_limit(model, 20_000_000, 10_000_000_000)
    assert last is not None and f"{last / 1e9:.3f}" == billions
    assert last == pytest.approx(log(1_995_000_000 / model.base_tickets) / model.growth * 1e9, abs=1)
    assert sales.estimate(model, last).tickets < 2_000_000_000 == sales.estimate(model, last + 1).tickets
    # A range that ends under it, starts at it, or is all past it.
    assert sales.last_under_limit(model, 20_000_000, 2_000_000_000) == 2_000_000_000
    assert sales.last_under_limit(model, last, 10_000_000_000) == last == sales.last_under_limit(model, last, last)
    assert sales.last_under_limit(model, last + 1, 10_000_000_000) is None


def test_an_estimate_names_the_draws_it_was_fitted_to() -> None:
    made = sales.estimate(POWERBALL, 1_000_000_000)
    assert (made.fitted_from, made.fitted_to) == (date(2025, 1, 1), date(2026, 12, 26))


def test_past_the_largest_jackpot_fitted_it_goes_on_and_says_so() -> None:
    at, past = sales.estimate(POWERBALL, 1_800_000_000), sales.estimate(POWERBALL, 1_800_000_001)
    assert (at.past_data, past.past_data) == (False, True)
    assert at.fitted_jackpot_max == past.fitted_jackpot_max == 1_800_000_000
    assert sales.estimate(POWERBALL, 2_000_000_000).tickets > past.tickets == at.tickets
    assert sales.estimate(MEGA_MILLIONS, 980_000_001).past_data


def test_a_mistyped_growth_gives_the_limit_not_an_error() -> None:
    """99.999, the largest the table holds, would be past a float at $10 billion."""
    assert sales.estimate(replace(POWERBALL, growth=99.999), 10_000_000_000).tickets == 2_000_000_000
