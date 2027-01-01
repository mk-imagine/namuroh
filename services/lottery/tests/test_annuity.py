"""The jackpot's payments and its cash (ADR 0025, section 3), against the
ADR's figures and a separate exact sum."""

from dataclasses import replace
from fractions import Fraction

import figures
import pytest
from figures import NO_TAX

from lottery import annuity
from lottery.rules import Version

JACKPOTS = [1_000_000, 20_000_000, 64_000_000, 123_456_789, 1_000_000_000, 2_040_000_000, 10_000_000_000]


def test_the_payments_sum_and_the_first_one() -> None:
    """ADR 0025: 30 payments rising 5% sum to 66.4388 times the first, which
    is 1.505% of the jackpot."""
    unrounded = replace(figures.POWERBALL, annuity_round=1)
    paid = annuity.payments(unrounded, 10**12)
    assert len(paid) == 30
    assert f"{sum(paid) / paid[0]:.4f}" == "66.4388"
    assert f"{100 * paid[0] / 10**12:.3f}" == "1.505"
    assert paid[29] / paid[28] == pytest.approx(1.05)


@pytest.mark.parametrize("version", figures.VERSIONS.values(), ids=lambda v: f"version {v.version_id}")
@pytest.mark.parametrize("jackpot", JACKPOTS)
def test_payments_are_rounded_down_and_the_first_takes_the_rest(version: Version, jackpot: int) -> None:
    paid = annuity.payments(version, jackpot)
    rise = Fraction(105, 100)
    whole = sum(rise**j for j in range(30))
    rounded = [int(jackpot * rise**k / whole) // 1000 * 1000 for k in range(30)]
    assert paid[1:] == rounded[1:]
    assert sum(paid) == jackpot
    assert 0 <= paid[0] - rounded[0] < 30_000


def test_payments_that_come_out_even_lose_nothing() -> None:
    level = replace(figures.POWERBALL, annuity_rise_percent=0.0)
    assert annuity.payments(level, 30_000_000) == [1_000_000] * 30
    # Of $2,041,000, 1,000 and 1,041 parts: the percent as written, not its nearest float.
    two = replace(figures.POWERBALL, annuity_payments=2, annuity_rise_percent=4.1)
    assert annuity.payments(two, 2_041_000) == [1_000_000, 1_041_000]


def test_the_cash_value_at_5_percent() -> None:
    """ADR 0025: about 45.15% of the advertised jackpot, 30 / 66.4388. The
    rounding pays under $30,000 of it early, which adds less than that."""
    unrounded = replace(figures.POWERBALL, annuity_round=1)
    assert f"{100 * annuity.cash_value(unrounded, 10**12, 5) / 10**12:.2f}" == "45.15"
    for jackpot in JACKPOTS:
        added = annuity.cash_value(figures.POWERBALL, jackpot, 5) - jackpot * 30 / 66.43884750301329
        assert 0 <= added < 30_000


@pytest.mark.parametrize("rate", [0, 3.5, 5, 15])
def test_the_present_value_discounts_from_the_first_payment(rate: float) -> None:
    paid = annuity.payments(figures.POWERBALL, 64_000_000)
    yearly = 1 + Fraction(str(rate)) / 100
    assert annuity.present_value(paid, rate) == pytest.approx(float(sum(p / yearly**k for k, p in enumerate(paid))))
    assert annuity.present_value(paid, 0) == 64_000_000


def test_each_payment_and_the_cash_are_taxed_in_their_own_year() -> None:
    taxes = figures.taxes(income=80_000)
    paid = annuity.payout(figures.POWERBALL, taxes, 64_000_000, 26_800_000, 5)
    assert [p.number for p in paid.payments] == list(range(1, 31))
    assert [p.gross for p in paid.payments] == annuity.payments(figures.POWERBALL, 64_000_000)
    for p in paid.payments:
        assert (p.tax, p.net) == (taxes.on(p.gross), taxes.net(p.gross))
    assert (paid.winners, paid.share, paid.cash) == (1, 64_000_000, 26_800_000)
    assert (paid.cash_tax, paid.cash_net) == (taxes.on(26_800_000), taxes.net(26_800_000))
    assert paid.tax_year == figures.YEAR
    assert paid.present_value == pytest.approx(sum(p.gross / 1.05 ** (p.number - 1) for p in paid.payments))
    assert paid.net_present_value == pytest.approx(sum(p.net / 1.05 ** (p.number - 1) for p in paid.payments))


def test_the_first_payment_reaches_the_top_bracket_above_44_million() -> None:
    """ADR 0025: above a jackpot of about $44 million. What the rounding adds
    to the first payment moves it from 45.0 to 44.2."""
    top = figures.STANDARD["single"] + figures.STARTS["single"][-1]
    assert annuity.payments(figures.POWERBALL, 43_900_000)[0] < top
    assert all(annuity.payments(figures.POWERBALL, a)[0] > top for a in range(44_200_000, 60_000_000, 10_000))


def test_the_cash_value_when_none_is_given() -> None:
    paid = annuity.payout(figures.POWERBALL, NO_TAX, 64_000_000, None, 5)
    assert paid.cash == paid.cash_net == paid.present_value == paid.net_present_value
    assert paid.cash == annuity.cash_value(figures.POWERBALL, 64_000_000, 5)


@pytest.mark.parametrize("rate", [0.5, 5, 7.25, 29.9])
def test_with_no_tax_the_equal_rate_is_the_one_the_cash_is_worth(rate: float) -> None:
    cash = annuity.cash_value(figures.POWERBALL, 64_000_000, rate)
    paid = annuity.payout(figures.POWERBALL, NO_TAX, 64_000_000, cash, 5)
    assert paid.equal_rate == pytest.approx(rate, abs=1e-6)


@pytest.mark.parametrize("winners", [1, 3])
def test_a_computed_cash_value_has_no_equal_rate(winners: int) -> None:
    """ADR 0026: it would only give back the rate it was computed at. The
    same cash, given, has one."""
    taxes, cash = figures.taxes(), annuity.cash_value(figures.POWERBALL, 64_000_000, 5)
    computed = annuity.payout(figures.POWERBALL, taxes, 64_000_000, None, 5, winners)
    given = annuity.payout(figures.POWERBALL, taxes, 64_000_000, cash, 5, winners)
    assert computed.equal_rate is None
    assert given.equal_rate is not None
    assert replace(given, equal_rate=None) == computed


def test_the_equal_rate_after_tax() -> None:
    """Smaller payments reach the high brackets with less of each, so the
    cash is worth taking only at a higher rate than its own."""
    cash = annuity.cash_value(figures.POWERBALL, 64_000_000, 5)
    paid = annuity.payout(figures.POWERBALL, figures.taxes(), 64_000_000, cash, 5)
    assert paid.equal_rate is not None and paid.equal_rate > 5
    worth = sum(p.net / (1 + paid.equal_rate / 100) ** (p.number - 1) for p in paid.payments)
    assert worth == pytest.approx(paid.cash_net, abs=0.01)
    joint = annuity.payout(figures.POWERBALL, figures.taxes("joint"), 64_000_000, cash, 5)
    assert joint.equal_rate is not None and joint.equal_rate > paid.equal_rate


def test_an_equal_rate_outside_0_to_30_percent_is_left_out() -> None:
    assert annuity.equal_rate([100.0, 130.0], 199.0) is None          # past 30%
    assert annuity.equal_rate([100.0, 130.0], 200.0) == pytest.approx(30, abs=1e-6)
    assert annuity.equal_rate([100.0, 130.0], 230.0) == pytest.approx(0, abs=1e-6)
    assert annuity.equal_rate([100.0, 130.0], 231.0) is None          # under 0
    assert annuity.payout(figures.POWERBALL, figures.taxes(), 64_000_000, 1, 5).equal_rate is None


def test_the_winners_share_equally() -> None:
    paid = annuity.payout(figures.POWERBALL, figures.taxes(), 100_000_000, 45_000_000, 5, winners=3)
    assert (paid.winners, paid.share, paid.cash) == (3, 33_333_333, 15_000_000)
    assert sum(p.gross for p in paid.payments) == 33_333_333
    assert all(p.gross % 1000 == 0 for p in paid.payments[1:])
    assert paid.cash_net == figures.taxes().net(15_000_000)


def test_a_share_too_small_to_spread_is_paid_at_once() -> None:
    """$10,000 each: every payment rounds down to nothing, and the first
    takes it all."""
    paid = annuity.payout(figures.POWERBALL, figures.taxes(), 1_000_000, None, 5, winners=100)
    assert [p.gross for p in paid.payments] == [10_000] + [0] * 29
