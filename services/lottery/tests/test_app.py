"""The rules' two reads and the current jackpots' (lottery.app) over the tests'
rows, checked against the contract itself."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any

import figures
import jsonschema_rs
import pytest
import rows
from asgi import Answer, call

from lottery.app import CONTRACT_FILE, Api
from lottery.db import Jackpot
from lottery.rules import Rules, build

# The tests' rows have a sales model for Powerball's newest rules alone. Here
# Mega Millions' have one too, so GET /current has both games.
MODELS = rows.ROWS["sales_models"]
RULES = build(rows.tables(sales_models=[*MODELS, *((version, *MODELS[0][1:]) for version in (3, 4))]))
APP = Api(lambda: RULES, today=lambda: "2026-12-19").application()
SCHEMA = json.loads(CONTRACT_FILE.read_text(encoding="utf-8"))


def checked(got: Answer, shape: str) -> Any:
    """The answer's JSON, valid against the contract, formats included."""
    validator = jsonschema_rs.Draft202012Validator({**SCHEMA, "$ref": f"#/$defs/{shape}"}, validate_formats=True)
    validator.validate(got.json())
    return got.json()


def test_games_in_force_today_by_name() -> None:
    got = call(APP, "GET", "/games")
    assert got.status == 200
    assert got.headers["cache-control"] == "public, max-age=300"
    assert got.headers["content-type"] == "application/json"
    games = checked(got, "Games")["games"]
    assert [(g["game"], g["first_draw"]) for g in games] == [
        ("mega-millions", "2025-04-08"), ("powerball", "2021-08-23")]
    assert games[1] == {
        "game": "powerball", "name": "Powerball", "first_draw": "2021-08-23", "price": 2, "white_max": 69,
        "special_max": 26, "draw_days": ["mon", "wed", "sat"], "source": "The rules, 2021", "read_on": "2026-12-19"}


def at(*when: int) -> int:
    return int(datetime(*when, tzinfo=UTC).timestamp()) * 1000   # type: ignore[arg-type, misc]


JACKPOTS = (
    Jackpot("powerball", date(2026, 12, 21), 2, 234_000_000, 101_000_000, at(2026, 12, 22, 3),
            at(2026, 12, 19, 10, 0, 7)),
    Jackpot("mega-millions", date(2026, 12, 22), 4, 87_000_000, 38_500_000, at(2026, 12, 23, 3, 45),
            at(2026, 12, 18, 10)),
)


def current(jackpots: tuple[Jackpot, ...] | None, rules: Rules = RULES) -> Answer:
    return call(Api(lambda: rules, lambda: jackpots, today=lambda: "2026-12-19").application(), "GET", "/current")


def test_the_current_jackpots_by_name() -> None:
    got = current(JACKPOTS)
    assert got.status == 200 and got.headers["cache-control"] == "public, max-age=300"
    answer = checked(got, "Current")
    assert answer["source"] == "California Lottery"
    assert [g["name"] for g in answer["games"]] == ["Mega Millions", "Powerball"]
    figures = {k: v for k, v in answer["games"][1].items() if k not in ("small", "jackpot_part", "total")}
    assert figures == {
        "game": "powerball", "name": "Powerball", "price": 2, "prizes_apply": "outside California", "tax_year": 2026,
        "tickets": figures["tickets"], "jackpot": 234_000_000, "cash": 101_000_000, "draw_date": "2026-12-21",
        "closes_at": "2026-12-22T03:00:00Z", "as_of": "2026-12-19T10:00:07Z"}


@pytest.mark.parametrize("rules, j", [
    *((RULES, j) for j in (
        *JACKPOTS,
        # Rules that a later version has replaced, by its draw's day.
        Jackpot("mega-millions", date(2025, 4, 4), 3, 50_000_000, 50_000_000, 2, 1),
        Jackpot("powerball", date(2026, 12, 21), 2, 10_000_000_000, 1, 2, 1))),
    # The entered tax tables, of two years, and both sales models: a draw on
    # either side of the new year, read on December 19.
    *((figures.RULES, j) for j in (
        *JACKPOTS, *(replace(JACKPOTS[0], draw_date=day) for day in (date(2026, 12, 30), date(2027, 1, 2))))),
])
def test_a_current_games_figures_are_its_values(rules: Rules, j: Jackpot) -> None:
    [game] = checked(current((j,), rules), "Current")["games"]
    query = f"on={j.draw_date}&jackpot={j.jackpot}&cash={j.cash}".encode()
    value = checked(call(Api(lambda: rules).application(), "GET", f"/games/{j.game_id}/value", query), "Value")
    assert (game["total"], game["small"], game["jackpot_part"]) == (
        value["total"], value["set_prizes"], value["tiers"][0]["returns"])
    for field in ("game", "name", "price", "prizes_apply", "tax_year", "tickets", "jackpot", "cash"):
        assert game[field] == value[field], field
    assert game["tax_year"] == max(2026, j.draw_date.year)   # 2026, the oldest entered, for a draw before it


def test_no_current_jackpot() -> None:
    """Switched off, or nothing read yet: an empty list, not an error."""
    for got in (current(()), call(APP, "GET", "/current")):
        assert got.status == 200 and checked(got, "Current")["games"] == []
    assert [g["game"] for g in checked(current(JACKPOTS[:1]), "Current")["games"]] == ["powerball"]


def test_a_game_with_no_sales_model_is_left_out_until_it_has_one(capsys: pytest.CaptureFixture[str]) -> None:
    """As after a change of rules. /value counts no other tickets then, and
    says so; here a return too high would stand with nothing to say it."""
    rules = build(rows.tables())
    app = Api(lambda: rules, lambda: JACKPOTS[::-1], today=lambda: "2026-12-19").application()
    value = call(app, "GET", "/games/mega-millions/value", b"jackpot=87000000&cash=38500000").json()
    assert (value["tickets"], value["tickets_from"]) == (0, "none")
    for _ in range(3):
        got = call(app, "GET", "/current")
        assert got.status == 200 and [g["game"] for g in checked(got, "Current")["games"]] == ["powerball"]
    [line] = [json.loads(x) for x in capsys.readouterr().out.splitlines()]   # once, not on every request
    assert (line["level"], line["game"], line["first_draw"]) == ("WARN", "mega-millions", "2025-04-08")
    assert "sales model" in line["msg"]
    rules = RULES
    games = checked(call(app, "GET", "/current"), "Current")["games"]
    assert [g["game"] for g in games] == ["mega-millions", "powerball"]
    assert all(g["tickets"] > 0 for g in games) and capsys.readouterr().out == ""


def test_jackpots_not_read_yet_are_no_empty_list() -> None:
    got = current(None)
    assert got.status == 503 and got.headers["cache-control"] == "no-store"
    checked(got, "Error")


def test_a_game_today() -> None:
    got = call(APP, "GET", "/games/powerball")
    game = checked(got, "Game")
    assert got.headers["cache-control"] == "public, max-age=300"
    assert game["first_draw"] == "2021-08-23"
    assert game["prizes_apply"] == "outside California"
    assert game["annuity"] == {"payments": 30, "rise_percent": 5.0, "round_to": 1000}
    assert game["tiers"][0] == {"rank": 1, "white": 5, "special": True, "odds": 292201338.0}
    assert game["tiers"][1]["prize"] == 1_000_000 and f"{game['tiers'][1]['odds']:.2f}" == "11688053.52"
    assert [t["rank"] for t in game["tiers"]] == list(range(1, 10))
    assert game["options"] == [{
        "option": "power-play", "price": 1, "assigned": "draw", "included": False, "sold_in_california": "no",
        "match5_prize": 2_000_000, "ten_x_max_jackpot": 150_000_000,
        "values": [{"multiplier": m, "weight": w, "conditional": c == "Y"} for m, w, c in rows.POWER_PLAY]}]


@pytest.mark.parametrize("on, first_draw, option", [
    ("2026-12-19", "2025-04-08", {"option": "multiplier", "price": 0, "assigned": "play", "included": True,
                                  "sold_in_california": "yes"}),
    ("2025-04-07", "2017-10-31", {"option": "megaplier", "price": 1, "assigned": "draw", "included": False,
                                  "sold_in_california": "not confirmed"}),
])
def test_a_game_on_a_day(on: str, first_draw: str, option: dict[str, object]) -> None:
    game = checked(call(APP, "GET", "/games/mega-millions", f"on={on}".encode()), "Game")
    assert game["first_draw"] == first_draw
    [got] = game["options"]
    del got["values"]
    assert got == option   # so no match5_prize, and no ten_x_max_jackpot


@pytest.mark.parametrize("path, query", [
    ("/games/nothing", b""), ("/games/powerball", b"on=2015-10-06"), ("/games/powerball", b"on=0000-01-01"),
])
def test_404(path: str, query: bytes) -> None:
    got = call(APP, "GET", path, query)
    assert got.status == 404
    assert checked(got, "Error") == {"error": "no such game, or no rules entered for that day"}
    assert got.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("path, query", [
    ("/games/powerball", b"on=SECRET"), ("/games/powerball", b"on=2026-02-30"), ("/games/powerball", b"on="),
    ("/games/powerball", b"on=2026-12-19&on=2026-12-19"), ("/games/SECRET", b""), ("/games/powerball\n", b""),
])
def test_400_and_the_log_never_repeats_it(path: str, query: bytes, capsys: pytest.CaptureFixture[str]) -> None:
    got = call(APP, "GET", path, query)
    out = capsys.readouterr().out
    assert got.status == 400
    checked(got, "Error")
    line = json.loads(out)
    assert line["msg"] == "refused" and line["where"] in ("on", "game")
    for text in ("SECRET", "2026-"):
        assert text not in got.body.decode()
        assert text not in out.replace(line["time"], "")


def test_an_undeclared_parameter_is_ignored() -> None:
    assert call(APP, "GET", "/games/powerball", b"on=2026-12-19&jackpot=5").status == 200
    assert call(APP, "GET", "/games", b"on=nonsense").status == 200


def test_head_is_answered() -> None:
    assert call(APP, "HEAD", "/games").status == 200
    assert call(APP, "HEAD", "/current").status == 200


@pytest.mark.parametrize("method, path", [
    ("GET", "/"), ("GET", "/current/"), ("POST", "/current"), ("GET", "/games/"), ("GET", "/games\n"), ("GET", "/games/powerball/"),
    ("GET", "/games/powerball/ev"), ("POST", "/games"), ("DELETE", "/games/powerball"), ("GET", "/openapi.json"),
])
def test_any_other_path_or_method_is_401(method: str, path: str) -> None:
    got = call(APP, method, path)
    assert got.status == 401 and got.headers["www-authenticate"] == "Bearer"
    checked(got, "Error")
