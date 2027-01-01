"""The three calculations' routes (lottery.app) over figures.py's: each
answer valid against the contract, ADR 0025's own results through them, what
an answer assumes, and that no query value, other income above all, reaches a
log line or a refusal."""

import json
from dataclasses import replace
from typing import Any

import figures
import pytest
from asgi import Answer, call
from test_app import checked

from lottery import annuity, value
from lottery.app import Api

APP = Api(lambda: figures.RULES, today=lambda: figures.TODAY).application()
SHAPES = {"value": "Value", "curve": "Curve", "payout": "Payout"}
# Each route's shortest request.
SHORTEST = {"value": "jackpot=1000000000", "curve": "", "payout": "jackpot=1000000000"}
ESTIMATE = {"tickets_low", "tickets_high", "fitted_from", "fitted_to", "fitted_jackpot_max"}
PAST = "2018-01-05"   # under Powerball's 2015 rules, and Mega Millions' of 2017


def ask(route: str, query: str = "", game: str = "powerball") -> Answer:
    return call(APP, "GET", f"/games/{game}/{route}", query.encode())


def get(route: str, query: str = "", game: str = "powerball") -> Any:
    got = ask(route, query, game)
    assert got.status == 200, got.body
    return checked(got, SHAPES[route])


def per_dollar(got: Any) -> tuple[str, str]:
    """Before and after tax, to the cent, as ADR 0025 gives them."""
    return f"{got['per_dollar_before_tax']:.2f}", f"{got['per_dollar_after_tax']:.2f}"


# The value.


def test_the_value_of_a_play() -> None:
    got = get("value", "jackpot=1000000000")
    tiers, set_prizes, total = got.pop("tiers"), got.pop("set_prizes"), got.pop("total")
    assert f"{got.pop('other_winners'):.2f}" == "0.15" and f"{got.pop('shared_chance'):.0%}" == "14%"
    assert 0.4515e9 < got.pop("cash") < 0.4516e9   # about 45.15% of the jackpot, at 5%
    # All the rest is what the answer assumes, and nothing the visitor typed
    # is missing from it but other income.
    assert got == {
        "game": "powerball", "name": "Powerball", "first_draw": "2021-08-23", "prizes_apply": "outside California",
        "jackpot": 1_000_000_000, "cash_from": "computed", "rate": 5, "price": 2,
        "tax_year": figures.YEAR, "filing": "single",
        "tickets": 45_000_000, "tickets_from": "estimated", "tickets_low": 34_200_000, "tickets_high": 62_600_000,
        "fitted_from": "2025-01-01", "fitted_to": "2026-12-26", "fitted_jackpot_max": 1_800_000_000}
    assert per_dollar(total) == ("0.88", "0.60")
    assert f"{set_prizes['before_tax']:.4f}" == "0.3199"

    assert [t["rank"] for t in tiers] == list(range(1, 10))
    assert "prize" not in tiers[0] and [t["prize"] for t in tiers[1:]] == [1_000_000, 50_000, 100, 100, 7, 7, 4, 4]
    rules = checked(call(APP, "GET", "/games/powerball"), "Game")
    assert [{k: v for k, v in t.items() if k != "returns"} for t in tiers] == rules["tiers"]
    for part in ("before_tax", "after_tax", "per_dollar_before_tax", "per_dollar_after_tax"):
        # Each is rounded by itself, to a millionth.
        assert sum(t["returns"][part] for t in tiers[1:]) == pytest.approx(set_prizes[part], abs=5e-6)
        assert tiers[0]["returns"][part] + set_prizes[part] == pytest.approx(total[part], abs=2e-6)
        assert round(total[part], 6) == total[part]
    for a in (set_prizes, total, *(t["returns"] for t in tiers)):
        assert a["per_dollar_before_tax"] == pytest.approx(a["before_tax"] / 2, abs=1e-6)
        assert a["per_dollar_after_tax"] == pytest.approx(a["after_tax"] / 2, abs=1e-6)


@pytest.mark.parametrize("game, query, before, after", [   # ADR 0025, Evidence
    ("powerball", "jackpot=1000000000&tickets=0", "0.93", "0.63"),
    ("powerball", "jackpot=2000000000", "1.18", "0.79"),
    ("powerball", "jackpot=2000000000&tickets=0", "1.71", "1.12"),
    ("mega-millions", "jackpot=1000000000", None, "0.40"),
    ("mega-millions", "jackpot=2000000000", None, "0.56"),
])
def test_the_values_the_adr_gives(game: str, query: str, before: str | None, after: str) -> None:
    got = per_dollar(get("value", query, game)["total"])
    assert got[1] == after and before in (None, got[0])


def test_december_19s_draw_with_its_own_cash_value() -> None:
    """ADR 0025's worked example. A given cash value needs no rate, so none is named."""
    got = get("value", "jackpot=64000000&cash=26800000&tickets=8110000&on=2026-12-19")
    assert (got["cash"], got["cash_from"], got["tickets_from"]) == (26_800_000, "given", "given")
    assert "rate" not in got and not ESTIMATE & set(got)
    assert f"{got['other_winners']:.3f}" == "0.028" and per_dollar(got["total"])[0] == "0.21"


def test_no_model_and_no_tickets() -> None:
    got = get("value", f"jackpot=1000000000&on={PAST}")
    assert (got["first_draw"], got["tickets"], got["tickets_from"]) == ("2015-10-07", 0, "none")
    assert got["other_winners"] == got["shared_chance"] == 0 and not ESTIMATE & set(got)


def test_a_small_chance_isnt_0() -> None:
    got = get("value", "jackpot=1000000000&tickets=1")
    assert got["other_winners"] == got["shared_chance"] == 3.42230e-9


# The options.


@pytest.mark.parametrize("route", ["value", "curve"])
@pytest.mark.parametrize("game, option, on, price", [
    ("powerball", "power-play", "2026-12-19", 3), ("powerball", "power-play", PAST, 3),
    ("mega-millions", "megaplier", PAST, 3)])
def test_a_bought_option(route: str, game: str, option: str, on: str, price: int) -> None:
    query = f"{SHORTEST[route]}&on={on}"
    without, bought = get(route, query, game), get(route, f"{query}&option={option}", game)
    assert (bought["option"], bought["price"]) == (option, price)
    assert "option" not in without and without["price"] == price - 1


def test_an_option_adds_to_the_set_prizes_alone() -> None:
    without, bought = (get("value", f"jackpot=1000000000{q}") for q in ("", "&option=power-play"))
    assert bought["set_prizes"]["before_tax"] > without["set_prizes"]["before_tax"] + 0.4
    assert bought["tiers"][0]["returns"]["before_tax"] == without["tiers"][0]["returns"]["before_tax"]


def test_an_included_option_is_in_the_price() -> None:
    got = get("value", "jackpot=1000000000", "mega-millions")
    assert got["price"] == 5 and "option" not in got and f"{got['set_prizes']['before_tax']:.4f}" == "1.1185"


@pytest.mark.parametrize("route", ["value", "curve"])
@pytest.mark.parametrize("game, query", [
    ("powerball", "option=megaplier"), ("mega-millions", "option=power-play"), ("mega-millions", "option=megaplier"),
    ("mega-millions", f"option=power-play&on={PAST}")])
def test_an_option_the_rules_dont_offer_is_400(
        route: str, game: str, query: str, capsys: pytest.CaptureFixture[str]) -> None:
    got = ask(route, f"{SHORTEST[route]}&{query}", game)
    assert got.status == 400
    assert checked(got, "Error") == {"error": "option: the rules in force don't offer it"}
    line = json.loads(capsys.readouterr().out)
    assert (line["where"], line["rule"]) == ("option", "offered")


# The tax year.


@pytest.mark.parametrize("today, query, used", [
    ("2026-12-31", "", 2026),                    # 2027's is entered, and waits for its first day
    ("2027-01-01", "", 2027),
    ("2027-01-01", "&on=2026-12-31", 2026),      # the draw's day decides, not today
    ("2026-12-31", "&on=2027-01-01", 2027),
    ("2027-12-31", "", 2027), ("2028-01-01", "", 2027),   # 2028's isn't entered
    ("2027-01-01", f"&on={PAST}", 2026)])        # before every year entered: the oldest
@pytest.mark.parametrize("filing", ["single", "joint"])
@pytest.mark.parametrize("route", SHAPES)
def test_the_tax_is_the_draws_years(route: str, filing: str, today: str, query: str, used: int) -> None:
    """Named in the answer, and used: with that year's tables alone, the
    answer is the same. Entered here: 2026's and 2027's."""
    def answer(*entered: int) -> Any:
        rules = replace(figures.RULES, tax_years=tuple(y for y in figures.RULES.tax_years if y.tax_year in entered))
        asked = f"{SHORTEST[route]}{query}&filing={filing}".removeprefix("&").encode()
        return checked(call(Api(lambda: rules, today=lambda: today).application(), "GET", f"/games/powerball/{route}",
                            asked), SHAPES[route])

    got = answer(2026, 2027)
    assert got["tax_year"] == used and got == answer(used)


# The curve.


def test_the_curve() -> None:
    got = get("curve")
    points = got.pop("points")
    even = got.pop("break_even_before_tax")
    assert 1_213_000_000 < even < 1_215_000_000   # ADR 0025: about $1.214 billion
    assert got == {   # no break-even after tax
        "game": "powerball", "name": "Powerball", "first_draw": "2021-08-23", "prizes_apply": "outside California",
        "rate": 5, "price": 2, "tax_year": figures.YEAR, "filing": "single", "tickets_from": "estimated",
        "fitted_from": "2025-01-01", "fitted_to": "2026-12-26", "fitted_jackpot_max": 1_800_000_000}
    assert (len(points), points[0]["jackpot"], points[-1]["jackpot"]) == (50, 20_000_000, 2_000_000_000)
    assert per_dollar(points[-1]) == ("1.18", "0.79")


@pytest.mark.parametrize("game, more", [
    ("powerball", ""), ("powerball", "&tickets=0"), ("powerball", "&option=power-play&income=90000&filing=joint"),
    ("mega-millions", "&rate=3.5"), ("powerball", f"&on={PAST}")])
def test_each_point_is_the_value_at_its_jackpot(game: str, more: str) -> None:
    """As the screen asks: 100 points, each a round $20 million."""
    got = get("curve", f"min_jackpot=60000000&max_jackpot=2040000000&points=100{more}", game)
    assert [p["jackpot"] for p in got["points"]] == list(range(60_000_000, 2_040_000_001, 20_000_000))
    for p in got["points"][::11]:
        alone = get("value", f"jackpot={p['jackpot']}{more}", game)
        assert (p["tickets"], p["shared_chance"]) == (alone["tickets"], alone["shared_chance"])
        assert per_dollar(p) == per_dollar(alone["total"])
        assert (got["tickets_from"], got["rate"]) == (alone["tickets_from"], alone["rate"])


def test_a_curve_with_given_tickets_names_no_fit() -> None:
    got = get("curve", "tickets=0")
    assert got["tickets_from"] == "given" and not ESTIMATE & set(got)
    assert 1_750_000_000 < got["break_even_after_tax"] < 1_770_000_000   # ADR 0025: about $1.76 billion
    past = get("curve", f"on={PAST}")
    assert past["tickets_from"] == "none" and not ESTIMATE & set(past)


# The payout.


def test_a_payout_with_a_computed_cash_value() -> None:
    got = get("payout", "jackpot=1000000000")
    cash, yearly = got.pop("lump_sum"), got.pop("annuity")
    assert got.pop("cash") == cash["gross"] == get("value", "jackpot=1000000000")["cash"]
    assert got == {   # and no equal rate: it would only give 5% back
        "game": "powerball", "name": "Powerball", "first_draw": "2021-08-23", "jackpot": 1_000_000_000,
        "cash_from": "computed", "winners": 1, "rate": 5, "tax_year": figures.YEAR, "filing": "single"}
    assert yearly["present_value"] == cash["gross"] and yearly["gross"] == 1_000_000_000
    # The first is 1.505% of the jackpot, and what the rounding leaves, under
    # $30,000 (ADR 0025, section 3).
    assert len(yearly["payments"]) == 30 and 15_050_000 < yearly["payments"][0]["gross"] < 15_082_000


@pytest.mark.parametrize("game, query, winners", [
    ("powerball", "jackpot=1000000000&cash=415000000&winners=3&income=80000&filing=joint&rate=4.5", 3),
    ("powerball", "jackpot=1000000000&winners=7", 7),
    ("mega-millions", "jackpot=98765432&cash=40000001&winners=6", 6),   # rounded apart, the net misses by a cent
    ("powerball", "jackpot=1000000&winners=100", 100),
])
def test_a_payout_adds_up_to_the_cent(game: str, query: str, winners: int) -> None:
    got = get("payout", query, game)
    cash, yearly = got["lump_sum"], got["annuity"]
    assert cash["gross"] == pytest.approx(got["cash"] / winners, abs=0.01)
    assert yearly["gross"] == got["jackpot"] // winners == sum(p["gross"] for p in yearly["payments"])
    assert [p["number"] for p in yearly["payments"]] == list(range(1, 31))
    for way in (cash, yearly, *yearly["payments"]):
        in_cents = [round(way[k] * 100) for k in ("gross", "tax", "net")]
        assert in_cents[0] - in_cents[1] == in_cents[2]
        assert [n / 100 for n in in_cents] == [way[k] for k in ("gross", "tax", "net")]
    assert yearly["tax"] == pytest.approx(sum(p["tax"] for p in yearly["payments"]), abs=0.15)
    for whole, part in (("present_value", "gross"), ("net_present_value", "net")):
        worth = sum(p[part] / (1 + got["rate"] / 100) ** k for k, p in enumerate(yearly["payments"]))
        assert yearly[whole] == pytest.approx(worth, abs=0.15)


def test_the_equal_rate_with_a_given_cash_value() -> None:
    got = get("payout", "jackpot=1000000000&cash=415000000")
    rate = got["equal_rate"]
    worth = sum(p["net"] / (1 + rate / 100) ** k for k, p in enumerate(got["annuity"]["payments"]))
    assert worth == pytest.approx(got["lump_sum"]["net"], rel=1e-5) and round(rate, 4) == rate
    assert got["cash_from"] == "given" and 5 < rate < 6
    # A cash value no rate from 0 to 30% gives.
    assert "equal_rate" not in get("payout", "jackpot=1000000000&cash=1")


# The parameters: ADR 0025, section 4's table.


CHOSEN = [("single", 0, 5.0), ("joint", 0, 5.0), ("single", 600_000, 5.0), ("joint", 250_000, 3.25)]


@pytest.mark.parametrize("filing, income, rate", CHOSEN)
def test_each_choice_reaches_the_calculation(filing: str, income: int, rate: float) -> None:
    """The routes against the functions themselves, called by hand."""
    more = f"&filing={filing}&income={income}&rate={rate}"
    asked = figures.play(filing=filing, income=income, rate=rate)

    got = get("value", f"jackpot=700000000{more}")
    want = value.value(asked, 700_000_000).per_dollar
    assert (got["filing"], got["rate"]) == (filing, rate)
    assert got["total"]["per_dollar_before_tax"] == pytest.approx(want.before_tax, abs=1e-6)
    assert got["total"]["per_dollar_after_tax"] == pytest.approx(want.after_tax, abs=1e-6)

    got = get("curve", f"min_jackpot=100000000&max_jackpot=700000000&points=3{more}")
    points = value.curve(asked, 100_000_000, 700_000_000, 3).points
    assert (got["filing"], got["rate"]) == (filing, rate)
    assert [p["per_dollar_after_tax"] for p in got["points"]] == pytest.approx(
        [p.per_dollar.after_tax for p in points], abs=1e-6)

    got = get("payout", f"jackpot=700000000{more}")
    paid = annuity.payout(figures.POWERBALL, asked.taxes, 700_000_000, None, rate)
    assert (got["filing"], got["rate"]) == (filing, rate)
    assert got["lump_sum"]["tax"] == pytest.approx(paid.cash_tax, abs=0.01)
    assert got["annuity"]["net_present_value"] == pytest.approx(paid.net_present_value, abs=0.01)


def test_those_choices_all_differ() -> None:
    returned = {figures.play(filing=f, income=i, rate=r) for f, i, r in CHOSEN}
    assert len({value.value(p, 700_000_000).per_dollar.after_tax for p in returned}) == len(CHOSEN)


DEFAULTS = {"rate": "5", "filing": "single", "income": "0"}


@pytest.mark.parametrize("route, given", [
    ("value", DEFAULTS), ("payout", {**DEFAULTS, "winners": "1"}),
    ("curve", {**DEFAULTS, "min_jackpot": "20000000", "max_jackpot": "2000000000", "points": "50"}),
])
def test_the_defaults(route: str, given: dict[str, str]) -> None:
    left_out = get(route, SHORTEST[route])
    for name, default in given.items():
        assert get(route, f"{SHORTEST[route]}&{name}={default}") == left_out
    assert get(route, f"{SHORTEST[route]}&on={figures.TODAY}") == left_out


@pytest.mark.parametrize("route, name, least, most, beside", [
    *((route, "jackpot", 1_000_000, 10_000_000_000, "") for route in ("value", "payout")),
    *((route, "cash", 1, 10_000_000_000, "jackpot=10000000000") for route in ("value", "payout")),
    *((route, "rate", 0, 15, SHORTEST[route]) for route in SHAPES),
    *((route, "tickets", 0, 2_000_000_000, SHORTEST[route]) for route in ("value", "curve")),
    *((route, "income", 0, 10_000_000, SHORTEST[route]) for route in SHAPES),
    ("payout", "winners", 1, 100, "jackpot=1000000"),
    ("curve", "min_jackpot", 1_000_000, 10_000_000_000, "max_jackpot=10000000000"),
    ("curve", "max_jackpot", 1_000_000, 10_000_000_000, "min_jackpot=1000000"),
    ("curve", "points", 2, 100, ""),
])
def test_each_range(route: str, name: str, least: int, most: int, beside: str) -> None:
    for n in (least, most):
        get(route, f"{beside}&{name}={n}")
    for n in (least - 1, most + 1):
        assert ask(route, f"{beside}&{name}={n}").status == 400


@pytest.mark.parametrize("route, query, ok", [
    ("value", "jackpot=5000000&cash=5000000", True), ("value", "jackpot=5000000&cash=5000001", False),
    ("payout", "jackpot=5000000&cash=5000000", True), ("payout", "jackpot=5000000&cash=5000001", False),
    ("curve", "min_jackpot=5000000&max_jackpot=5000000", True),
    ("curve", "min_jackpot=5000001&max_jackpot=5000000", False),
    ("curve", "max_jackpot=20000000", True), ("curve", "max_jackpot=19999999", False),   # the default minimum
    ("curve", "min_jackpot=2000000000", True), ("curve", "min_jackpot=2000000001", False),   # and maximum
])
def test_the_order_of_two(route: str, query: str, ok: bool, capsys: pytest.CaptureFixture[str]) -> None:
    got = ask(route, query)
    assert got.status == (200 if ok else 400)
    if not ok:
        low, high = ("min_jackpot", "max_jackpot") if route == "curve" else ("cash", "jackpot")
        assert checked(got, "Error") == {"error": f"{low}: the value is above {high}"}
        line = json.loads(capsys.readouterr().out)
        assert (line["where"], line["rule"]) == (low, f"at most {high}")


@pytest.mark.parametrize("route", ["value", "payout"])
def test_a_jackpot_is_required(route: str) -> None:
    assert ask(route).status == 400


@pytest.mark.parametrize("route", SHAPES)
@pytest.mark.parametrize("game, more", [("nothing", ""), ("powerball", "&on=2015-10-06")])
def test_404(route: str, game: str, more: str) -> None:
    got = ask(route, SHORTEST[route] + more, game)
    assert got.status == 404 and got.headers["cache-control"] == "no-store"
    assert checked(got, "Error") == {"error": "no such game, or no rules entered for that day"}


@pytest.mark.parametrize("route", SHAPES)
def test_other_methods_and_paths_are_401(route: str) -> None:
    assert call(APP, "POST", f"/games/powerball/{route}").status == 401
    assert call(APP, "GET", f"/games/powerball/{route}/").status == 401
    assert call(APP, "HEAD", f"/games/powerball/{route}", SHORTEST[route].encode()).status == 200


# Other income is private.


@pytest.mark.parametrize("route", SHAPES)
def test_no_cache_keeps_an_answer_to_other_income(route: str) -> None:
    query = SHORTEST[route]
    for more in ("", "&income=0", "&filing=joint"):
        assert ask(route, query + more).headers["cache-control"] == "public, max-age=300"
    for income in (1, 87_654):
        assert ask(route, f"{query}&income={income}").headers["cache-control"] == "no-store"


@pytest.mark.parametrize("route", SHAPES)
def test_an_answer_neither_logs_nor_repeats_other_income(route: str, capsys: pytest.CaptureFixture[str]) -> None:
    got = ask(route, f"{SHORTEST[route]}&income=87654")
    assert got.status == 200 and b"87654" not in got.body and "income" not in got.json()
    assert capsys.readouterr() == ("", "")


# Every way a request is refused, with an income of 87654 in it, or something
# else that says 87654.
REFUSED = [
    "income=87654.5", "income=8765400000", "income=-87654", "income=$87654", "income=87,654",
    "income=87654&income=87654", "income=%FF87654", "income=87654e400", "income=87654&on=2026-87-65",
    "income=87654&rate=87654", "income=87654&tickets=87654.5", "income=87654&option=87654",
    "income=87654&filing=87654", "income=87654&option=megaplier", "income=87654&on=1987-06-05",
    "income=87654&jackpot=87654", "income=87654&cash=87654.5", "income=87654&winners=87654",
    "income=87654&points=87654", "income=87654&jackpot=5087654&cash=6087654",
    "income=87654&min_jackpot=6087654&max_jackpot=5087654",
]


def refused(route: str, query: str) -> Answer:
    return ask(route, query if "jackpot=" in query else f"{SHORTEST[route]}&{query}")


@pytest.mark.parametrize("route", SHAPES)
@pytest.mark.parametrize("query", REFUSED)
def test_a_refusal_never_repeats_a_value(route: str, query: str, capsys: pytest.CaptureFixture[str]) -> None:
    got = refused(route, query)
    out, err = capsys.readouterr()
    said = got.body.decode() + str(got.headers) + "".join(
        str({k: v for k, v in json.loads(line).items() if k != "time"}) for line in out.splitlines())
    if got.status == 200:   # a parameter this route doesn't have, which it ignores
        assert out == "" and got.headers["cache-control"] == "no-store"
    else:
        assert got.status in (400, 404) and err == ""
        for text in ("87654", "87,654", "2026-87", "1987"):
            assert text not in said


def test_each_of_those_is_refused_by_some_route() -> None:
    for query in REFUSED:
        assert any(refused(route, query).status != 200 for route in SHAPES), query


@pytest.mark.parametrize("route, broken", [("value", "value"), ("curve", "curve")])
def test_a_failure_logs_no_value(
        route: str, broken: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def fails(play: value.Play, *_: object) -> None:
        raise ValueError(f"can't tax {play.taxes.other_income}")

    monkeypatch.setattr(value, broken, fails)
    got = ask(route, f"{SHORTEST[route]}&income=87654")
    out, err = capsys.readouterr()
    assert got.status == 500 and checked(got, "Error") == {"error": "internal error"}
    assert "ValueError" in out and "87654" not in out + err
