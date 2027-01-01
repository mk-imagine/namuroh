"""A play's average return (ADR 0025, section 3), against the figures the
ADR's Evidence gives, worked out before this code, and against separate sums."""

from collections.abc import Callable
from dataclasses import replace
from fractions import Fraction
from math import comb, exp, factorial, fsum, log2

import figures
import pytest
from figures import MEGA_MILLIONS, MEGA_MILLIONS_2017, NO_TAX, POWERBALL, POWERBALL_2015, play

from lottery import annuity, sales, value
from lottery.rules import Version
from lottery.tax import Taxes, in_use
from lottery.value import Amount

POWERBALL_ODDS, MEGA_MILLIONS_ODDS = 292_201_338, 290_472_336   # 1 in, as the rules print them
LINE = 150_000_000   # Power Play's 10X is in play up to it


def exact_set_prizes(version: Version, multiplied: Callable[[int], Fraction]) -> Fraction:
    """Each prize as an average number of dollars, from the matrix."""
    w, s = version.white_max, version.special_max
    total = Fraction(0)
    for t in version.tiers:
        if t.prize is not None:
            ways = comb(5, t.white) * comb(w - 5, 5 - t.white) * (1 if t.special else s - 1)
            total += Fraction(ways, comb(w, 5) * s) * multiplied(t.prize)
    return total


# The set prizes.

def test_the_set_prizes_return() -> None:
    """ADR 0025, Evidence: $0.3199 a $2 play, 15.99% of sales, and $1.1185 a
    $5 play, 22.37%."""
    powerball = value.value(play(), 20_000_000).set_prizes.before_tax
    assert f"{powerball:.4f}" == "0.3199" and f"{100 * powerball / 2:.2f}" == "15.99"
    mega = value.value(play(MEGA_MILLIONS), 20_000_000).set_prizes.before_tax
    assert f"{mega:.4f}" == "1.1185" and f"{100 * mega / 5:.2f}" == "22.37"
    assert powerball == pytest.approx(float(exact_set_prizes(POWERBALL, Fraction)))
    average = Fraction(2 * 15 + 3 * 10 + 4 * 4 + 5 * 2 + 10 * 1, 32)
    assert mega == pytest.approx(float(exact_set_prizes(MEGA_MILLIONS, lambda p: p * average)))


@pytest.mark.parametrize("jackpot, printed", [(LINE, "0.4997"), (LINE + 1, "0.4593"), (20_000_000, "0.4997")])
@pytest.mark.parametrize("version", [POWERBALL, POWERBALL_2015])
def test_power_play_across_the_10x_line(version: Version, jackpot: int, printed: str) -> None:
    """ADR 0025, Evidence: what Power Play adds, for its $1."""
    without = value.value(play(version), jackpot).set_prizes.before_tax
    with_it = value.value(play(version, "power-play"), jackpot).set_prizes.before_tax
    assert f"{with_it - without:.4f}" == printed


def test_match_5_with_power_play_is_2_million_whatever_the_multiplier() -> None:
    for jackpot in (LINE, LINE + 1):
        match_5 = value.value(play(option="power-play"), jackpot).tiers[0]
        assert (match_5.tier.white, match_5.tier.special) == (5, False)
        assert match_5.value.before_tax == pytest.approx(match_5.chance * 2_000_000)
    taxed = figures.taxes().net(2_000_000)
    assert match_5.value.after_tax == pytest.approx(match_5.chance * taxed)


def test_the_megaplier_multiplies_every_set_prize() -> None:
    average = Fraction(5 * 1 + 4 * 3 + 3 * 6 + 2 * 5, 15)
    got = value.value(play(MEGA_MILLIONS_2017, "megaplier"), 10**9)
    exact = float(exact_set_prizes(MEGA_MILLIONS_2017, lambda p: p * average))
    assert got.set_prizes.before_tax == pytest.approx(exact)
    assert got.tiers[0].value.before_tax == pytest.approx(got.tiers[0].chance * 3_000_000)


def test_the_option_in_play() -> None:
    included = value.chosen(MEGA_MILLIONS, None)
    assert included is not None and included.option_id == "multiplier"
    assert value.chosen(POWERBALL, None) is None
    assert value.chosen(MEGA_MILLIONS_2017, None) is None
    bought = value.chosen(POWERBALL, "power-play")
    assert bought is not None and bought.option_id == "power-play"
    for version, option in ((POWERBALL, "megaplier"), (MEGA_MILLIONS, "megaplier"), (MEGA_MILLIONS, "power-play")):
        with pytest.raises(value.NoSuchOption):
            value.chosen(version, option)


def test_each_prize_is_taxed_alone_at_every_multiplier() -> None:
    """Mega Millions' Match 4 + Mega Ball, $10,000, at 2 to 10 times."""
    got = value.value(play(MEGA_MILLIONS, income=60_000), 10**9)
    tier = got.tiers[1]
    assert (tier.tier.white, tier.tier.special, tier.tier.prize) == (4, True, 10_000)
    taxes = figures.taxes(income=60_000)
    average = sum(w * taxes.net(10_000 * m) for m, w in ((2, 15), (3, 10), (4, 4), (5, 2), (10, 1))) / 32
    assert tier.value.after_tax == pytest.approx(average / 893_761.03, rel=1e-6)
    assert tier.value.before_tax > tier.value.after_tax


# The jackpot, shared.

@pytest.mark.parametrize("tickets", [0, 1, 1000, 8_110_000, 292_201_338, 2_000_000_000])
def test_the_sum_with_no_tax_is_the_closed_form(tickets: int) -> None:
    drawn = value.others(play(tickets=tickets), 10**9, 1 / POWERBALL_ODDS)
    got = value.shared(451_550_961.0, drawn, NO_TAX)
    assert got.after_tax == pytest.approx(got.before_tax, rel=1e-11)


@pytest.mark.parametrize("tickets", [0, 1, 45_000_000, 263_000_000, 2_000_000_000])
def test_the_shared_jackpot_against_a_direct_sum(tickets: int) -> None:
    mean = tickets / POWERBALL_ODDS
    chances = [exp(-mean) * mean**k / factorial(k) for k in range(120)]
    net = figures.taxes(income=50_000).net
    got = value.value(play(tickets=tickets, income=50_000), 10**9, 450_000_000)
    assert got.jackpot_value.before_tax == pytest.approx(
        fsum(p * 450_000_000 / (k + 1) for k, p in enumerate(chances)) / POWERBALL_ODDS, rel=1e-10)
    assert got.jackpot_value.after_tax == pytest.approx(
        fsum(p * net(450_000_000 / (k + 1)) for k, p in enumerate(chances)) / POWERBALL_ODDS, rel=1e-10)


def test_one_other_ticket_keeps_its_digits() -> None:
    """1 - e^(-x) would lose half of them at x = 3.4 in a billion."""
    drawn = value.others(play(tickets=1), 10**9, 1 / POWERBALL_ODDS)
    x = Fraction(1, POWERBALL_ODDS)
    assert drawn.shared_chance == pytest.approx(float(x - x**2 / 2 + x**3 / 6), rel=1e-14)
    assert value.shared(1.0, drawn, NO_TAX).before_tax == pytest.approx(float(1 - x / 2 + x**2 / 6), rel=1e-14)


@pytest.mark.parametrize("odds", [POWERBALL_ODDS, MEGA_MILLIONS_ODDS, 302_575_350])
def test_the_sum_over_the_winners_is_short_and_leaves_almost_nothing(odds: int) -> None:
    """ADR 0025: under 64 terms at 2,000,000,000 tickets, for every version."""
    mean = 2_000_000_000 / odds
    chances = value.winner_counts(mean)
    assert len(chances) < 64
    assert sum(exp(-mean) * mean**k / factorial(k) for k in range(len(chances), 150)) < 1e-12
    assert value.winner_counts(0.0) == [1.0]


def test_a_sum_that_would_never_end_is_refused() -> None:
    with pytest.raises(ValueError):
        value.winner_counts(1000.0)


def test_december_19_2026s_draw() -> None:
    """ADR 0025, Evidence: 8.11 million tickets and $26.8 million in cash."""
    got = value.value(play(tickets=8_110_000), 64_000_000, 26_800_000)
    assert f"{got.others.other_winners:.3f}" == "0.028"
    assert f"{got.jackpot_value.before_tax * POWERBALL_ODDS / 26_800_000:.3f}" == "0.986"
    assert f"{got.per_dollar.before_tax:.2f}" == "0.21"


def test_the_parts_add_up() -> None:
    got = value.value(play(option="power-play", income=40_000), 700_000_000)
    assert [t.tier.rank for t in got.tiers] == list(range(2, 10))
    for tax in ("before_tax", "after_tax"):
        parts = [getattr(t.value, tax) for t in got.tiers]
        assert getattr(got.set_prizes, tax) == pytest.approx(sum(parts))
        whole = getattr(got.set_prizes, tax) + getattr(got.jackpot_value, tax)
        assert getattr(got.total, tax) == pytest.approx(whole)
        assert getattr(got.per_dollar, tax) == pytest.approx(whole / 3)   # Power Play's dollar is paid too
    assert got.price == 3
    assert (value.value(play(), 10**9).price, value.value(play(MEGA_MILLIONS), 10**9).price) == (2, 5)


# The other tickets.

def test_the_answer_says_whose_tickets_it_used() -> None:
    estimated = value.value(play(), 10**9).others
    assert (estimated.tickets, estimated.tickets_from) == (45_000_000, "estimated")
    assert estimated.estimate is not None and estimated.estimate.tickets == 45_000_000
    given = value.value(play(tickets=0), 10**9).others
    assert (given.tickets, given.tickets_from, given.estimate, given.shared_chance) == (0, "given", None, 0)
    # The same number, given: the same answer.
    assert value.value(play(tickets=45_000_000), 10**9).total == value.value(play(), 10**9).total


@pytest.mark.parametrize("version", [POWERBALL_2015, MEGA_MILLIONS_2017])
def test_a_version_with_no_sales_model_has_no_other_tickets(version: Version) -> None:
    got = value.value(play(version), 10**9)
    assert (got.others.tickets, got.others.tickets_from, got.others.estimate) == (0, "none", None)
    assert got.others.shared_chance == got.others.other_winners == 0
    assert got.total == value.value(play(version, tickets=0), 10**9).total


# The ADR's Evidence, on Powerball's return.

@pytest.mark.parametrize("jackpot, winners, percent, before, after", [
    (500, "0.06", 6, ("0.55", "0.53"), ("0.39", "0.38")),
    (1000, "0.15", 14, ("0.93", "0.88"), ("0.63", "0.60")),
    (1500, "0.37", 31, ("1.32", "1.13"), ("0.87", "0.75")),
    (2000, "0.90", 59, ("1.71", "1.18"), ("1.12", "0.79")),
])
def test_powerballs_return_alone_and_with_estimated_sales(
        jackpot: int, winners: str, percent: int, before: tuple[str, str], after: tuple[str, str]) -> None:
    alone, estimated = (value.value(play(tickets=n), jackpot * 1_000_000) for n in (0, None))
    assert f"{estimated.others.other_winners:.2f}" == winners
    assert round(100 * estimated.others.shared_chance) == percent
    assert (f"{alone.per_dollar.before_tax:.2f}", f"{estimated.per_dollar.before_tax:.2f}") == before
    assert (f"{alone.per_dollar.after_tax:.2f}", f"{estimated.per_dollar.after_tax:.2f}") == after


def test_after_tax_it_never_pays_back_up_to_2_04_billion() -> None:
    got = value.curve(play(), 20_000_000, 2_040_000_000, 100)
    assert got.break_even_after_tax is None
    best = max(got.points, key=lambda p: p.per_dollar.after_tax)
    assert f"{best.per_dollar.after_tax:.2f}" == "0.79"
    assert f"{best.jackpot / 1e9:.1f}" == "1.9"


def test_after_tax_at_the_low_end_of_the_estimated_sales() -> None:
    """ADR 0025, Evidence: the best is 85 cents."""
    best = 0.0
    for jackpot in range(20_000_000, 2_040_000_001, 20_200_000):
        estimate = value.value(play(), jackpot).others.estimate
        assert estimate is not None
        best = max(best, value.value(play(tickets=estimate.low), jackpot).per_dollar.after_tax)
    assert f"{best:.2f}" == "0.85"


@pytest.mark.parametrize("rate, best", [
    (2, "1.17"), (3, "1.02"), (4, "0.89"), (5, "0.79"), (5.5, "0.75"), (6, "0.71")])
def test_what_the_rate_does_to_powerballs_best_return(rate: float, best: str) -> None:
    """ADR 0025, Evidence (revised by ADR 0026): after tax, estimated sales."""
    got = value.curve(play(rate=rate), 20_000_000, 2_040_000_000, 100)
    assert f"{max(p.per_dollar.after_tax for p in got.points):.2f}" == best
    assert (got.break_even_after_tax is not None) == (rate <= 3)


def test_powerball_pays_back_after_tax_from_a_rate_of_3_1_percent_down() -> None:
    at, over = (value.curve(play(rate=r), 20_000_000, 2_040_000_000, 100) for r in (3.1, 3.2))
    assert at.break_even_after_tax is not None and over.break_even_after_tax is None


def test_mega_millions_with_estimated_sales_never_pays_back() -> None:
    """ADR 0025, Evidence (revised by ADR 0026): at any jackpot the routes take."""
    for jackpot, after in ((1_000_000_000, "0.40"), (2_000_000_000, "0.56")):
        assert f"{value.value(play(MEGA_MILLIONS), jackpot).per_dollar.after_tax:.2f}" == after
    got = value.curve(play(MEGA_MILLIONS), 1_000_000, 10_000_000_000, 100)
    assert got.break_even_before_tax is None and got.break_even_after_tax is None
    for tax, most in (("before_tax", "0.88"), ("after_tax", "0.62")):
        best = max(got.points, key=lambda p: getattr(p.per_dollar, tax))
        assert f"{getattr(best.per_dollar, tax):.2f}" == most
        assert f"{best.jackpot / 1e9:.1f}" == "2.8"


# The break-even.

def pays_from(version: Version, tax: str) -> float:
    """The cash value from which a play alone returns its price, by bisection
    on the whole answer."""
    low, high = 0.0, 1e10
    while high - low > 1000:
        middle = (low + high) / 2
        got = value.value(play(version, tickets=0), 10**10, middle)
        low, high = (low, middle) if getattr(got.per_dollar, tax) >= 1 else (middle, high)
    return high


def test_the_break_even_cash_jackpots() -> None:
    """ADR 0025, Evidence, with no one sharing: about $491 and $794 million
    for Powerball, $1.13 and $1.83 billion for Mega Millions."""
    assert round(pays_from(POWERBALL, "before_tax") / 1e6) == 491
    assert round(pays_from(POWERBALL, "after_tax") / 1e6) == 794
    assert f"{pays_from(MEGA_MILLIONS, 'before_tax') / 1e9:.2f}" == "1.13"
    assert f"{pays_from(MEGA_MILLIONS, 'after_tax') / 1e9:.2f}" == "1.83"


def test_alone_a_play_pays_back_after_tax_from_1_76_billion() -> None:
    got = value.curve(play(tickets=0), 20_000_000, 2_000_000_000, 50)
    assert got.break_even_after_tax is not None and got.break_even_before_tax is not None
    assert f"{got.break_even_after_tax / 1e9:.2f}" == "1.76"
    # Before tax: the cash jackpot above, over 45.15% of the advertised one.
    assert got.break_even_before_tax == pytest.approx(490_936_628 / 0.4515, rel=1e-3)
    for jackpot, tax in ((got.break_even_before_tax, "before_tax"), (got.break_even_after_tax, "after_tax")):
        assert getattr(value.value(play(tickets=0), jackpot).per_dollar, tax) >= 1
        assert getattr(value.value(play(tickets=0), jackpot - 100_000).per_dollar, tax) < 1


def test_a_return_that_crosses_1_twice_gives_the_first() -> None:
    """Before tax, with estimated sales: up at about $1.21 billion, and down
    again before $3 billion, so both ends of the range are under 1."""
    got = value.curve(play(), 20_000_000, 3_000_000_000, 100)
    returns = [p.per_dollar.before_tax for p in got.points]
    above = [p.jackpot for p in got.points if p.per_dollar.before_tax >= 1]
    assert returns[0] < 1 and returns[-1] < 1 and above
    first = got.break_even_before_tax
    assert first is not None and above[0] - 30_200_000 < first <= above[0]
    assert value.value(play(), first).per_dollar.before_tax >= 1
    assert value.value(play(), first - 100_000).per_dollar.before_tax < 1


def test_no_break_even_comes_from_the_estimates_limit() -> None:
    """Past the limit the jackpot grows and the tickets don't: Powerball
    returns its price again, before tax, from about $7.45 billion."""
    whole = value.curve(play(), 20_000_000, 10_000_000_000, 100)
    assert whole.points[-1].per_dollar.before_tax > 1
    assert whole.break_even_before_tax is not None and f"{whole.break_even_before_tax / 1e9:.3f}" == "1.214"
    # From $3 billion, under the limit; from $5 billion, past it; from $8 billion, already returning the price.
    for low in (3_000_000_000, 5_000_000_000, 8_000_000_000):
        assert value.curve(play(), low, 10_000_000_000, 2).break_even_before_tax is None
    # After tax too, at a rate low enough to reach it.
    for low in (5_000_000_000, 8_000_000_000):
        past = value.curve(play(rate=2), low, 10_000_000_000, 2)
        assert past.points[-1].per_dollar.after_tax > 1 and past.break_even_after_tax is None
    # The same number given isn't an estimate, and the whole range is searched.
    given = value.curve(play(tickets=2_000_000_000), 3_000_000_000, 10_000_000_000, 2)
    assert given.break_even_before_tax is not None and f"{given.break_even_before_tax / 1e9:.2f}" == "7.45"
    given = value.curve(play(tickets=2_000_000_000), 8_000_000_000, 10_000_000_000, 2)
    assert given.break_even_before_tax == 8_000_000_000
    none = value.curve(play(POWERBALL_2015), 5_000_000_000, 10_000_000_000, 2)
    assert none.break_even_before_tax == none.break_even_after_tax == 5_000_000_000


def test_a_crossing_just_under_the_limit_is_found() -> None:
    """With sales that meet the limit at about $7.47 billion, just past the
    crossing, and before the next of the whole range's 100 steps."""
    assert POWERBALL.sales is not None
    model = replace(POWERBALL.sales, base_tickets=1_900_000_000, growth=0.00653)
    asked = play(replace(POWERBALL, sales=model))
    low, high = 20_000_000, 10_000_000_000
    last = sales.last_under_limit(model, low, high)
    found = value.curve(asked, low, high, 2).break_even_before_tax
    assert last is not None and found is not None and found <= last
    assert not any(found <= low + (high - low) * i // 100 <= last for i in range(101))
    at, under = (value.value(asked, jackpot).per_dollar.before_tax for jackpot in (found, found - 100_000))
    assert at >= 1 > under


def test_the_break_even_search() -> None:
    low, high = 20_000_000, 2_000_000_000
    asked: list[int] = []

    def from_to(start: int, end: int) -> Callable[[int], bool]:
        def pays(jackpot: int) -> bool:
            asked.append(jackpot)
            return start <= jackpot <= end
        return pays

    for start, end in ((900_000_000, 10**10), (900_000_000, 950_000_000), (high, high), (low + 1, high)):
        found = value.break_even(from_to(start, end), low, high)
        assert found is not None and start <= found <= start + 100_000
    # At most the scan's 101, and a step's bisection.
    asked.clear()
    value.break_even(from_to(high, high), low, high)
    assert len(asked) <= 101 + log2((high - low) / 100 / 100_000) + 1
    assert value.break_even(from_to(high + 1, 10**10), low, high) is None
    # A play that already pays back at the start: the start.
    assert value.break_even(from_to(1, 10**10), low, high) == low
    assert value.break_even(from_to(1, 10**10), low, low) == low
    assert value.break_even(from_to(high, high), low, low) is None


# The curve.

@pytest.mark.parametrize("version, option, tickets", [
    (POWERBALL, None, None), (POWERBALL, "power-play", 5_000_000), (MEGA_MILLIONS, None, None)])
def test_each_point_is_the_value_at_its_jackpot(version: Version, option: str | None, tickets: int | None) -> None:
    """Across the 10X line too."""
    asked = play(version, option, tickets, "joint", 90_000, 4.0)
    got = value.curve(asked, LINE - 10_000_000, LINE + 10_000_000, 5)
    assert [p.jackpot for p in got.points] == [LINE + d * 5_000_000 for d in range(-2, 3)]
    assert got.price == asked.price
    for point in got.points:
        alone = value.value(asked, point.jackpot)
        assert (point.cash, point.others, point.per_dollar) == (alone.cash, alone.others, alone.per_dollar)


def test_the_curve_names_its_models_largest_jackpot_once() -> None:
    def largest(asked: value.Play) -> int | None:
        return value.curve(asked, 20_000_000, 2_000_000_000, 2).fitted_jackpot_max

    assert (largest(play()), largest(play(MEGA_MILLIONS))) == (1_800_000_000, 980_000_000)
    assert largest(play(tickets=45_000_000)) is None
    assert largest(play(POWERBALL_2015)) is None


def test_every_taxed_answer_names_its_tax_year() -> None:
    single = replace(in_use(figures.RULES.tax_years, "single", figures.YEAR), tax_year=figures.YEAR + 1)
    asked = replace(play(), taxes=Taxes(single, 0))
    assert value.value(asked, 10**9).tax_year == figures.YEAR + 1
    assert value.curve(asked, 10**9, 2 * 10**9, 2).tax_year == figures.YEAR + 1
    assert annuity.payout(POWERBALL, asked.taxes, 10**9, None, 5).tax_year == figures.YEAR + 1


def test_the_curves_steps() -> None:
    got = value.curve(play(tickets=7), 20_000_000, 2_000_000_000, 100)
    jackpots = [p.jackpot for p in got.points]
    assert (len(jackpots), jackpots[0], jackpots[-1]) == (100, 20_000_000, 2_000_000_000)
    assert {b - a for a, b in zip(jackpots, jackpots[1:], strict=False)} == {20_000_000}
    assert {p.others.tickets for p in got.points} == {7}
    ends = value.curve(play(), 20_000_000, 2_000_000_000, 2)
    assert [p.jackpot for p in ends.points] == [20_000_000, 2_000_000_000]
    assert len({p.others.tickets for p in ends.points}) == 2
    level = value.curve(play(), 10**9, 10**9, 3)
    assert [p.jackpot for p in level.points] == [10**9] * 3


def test_the_return_never_exceeds_what_a_play_alone_gets() -> None:
    for jackpot in (20_000_000, 10**9, 10**10):
        counted = [value.value(play(tickets=n), jackpot).per_dollar for n in (0, 10**6, 10**8, 2 * 10**9)]
        assert counted == sorted(counted, key=lambda a: -a.before_tax) == sorted(counted, key=lambda a: -a.after_tax)
        assert all(a.after_tax <= a.before_tax for a in counted)


def test_amounts() -> None:
    a = Amount(6.0, 4.0)
    assert (a + Amount(1.0, 2.0), a.times(0.5), a.per(2)) == (Amount(7.0, 6.0), Amount(3.0, 2.0), Amount(3.0, 2.0))
