"""The rules' two reads (lottery.app) over the tests' rows, checked against the
contract itself."""

import json
from typing import Any

import jsonschema_rs
import pytest
import rows
from asgi import Answer, call

from lottery.app import CONTRACT_FILE, Api
from lottery.rules import build

RULES = build(rows.tables())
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


@pytest.mark.parametrize("method, path", [
    ("GET", "/"), ("GET", "/games/"), ("GET", "/games\n"), ("GET", "/games/powerball/"),
    ("GET", "/games/powerball/ev"), ("POST", "/games"), ("DELETE", "/games/powerball"), ("GET", "/openapi.json"),
])
def test_any_other_path_or_method_is_401(method: str, path: str) -> None:
    got = call(APP, method, path)
    assert got.status == 401 and got.headers["www-authenticate"] == "Bearer"
    checked(got, "Error")
