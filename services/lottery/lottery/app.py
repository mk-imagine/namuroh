"""The routes (contracts/lottery/, ADR 0025 section 4), all public: the
gateway will forward them with no token, and the service reads none. Every
other path and method answers 401 (namuroh.web). An answer is built from the
generated types, so a changed contract fails the type check."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from msgspec import UNSET
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from namuroh import web
from namuroh.check import Contract

from . import contract, odds
from .rules import Option, Rules, Tier, Version

CONTRACT_FILE = Path(__file__).with_name("contract.json")
# The answers change only with the rules.
CACHED = {"Cache-Control": "public, max-age=300"}
# California pays every tier below the jackpot from a pool, so the rules'
# national fixed prizes hold elsewhere (ADR 0025, sections 1 and 3).
PRIZES_APPLY = "outside California"
# Whether California sells each option (ADR 0025, section 1). One that isn't
# here hasn't been confirmed.
SOLD_IN_CALIFORNIA = {
    "power-play": contract.SoldInCalifornia.no,
    "megaplier": contract.SoldInCalifornia.not_confirmed,
    "multiplier": contract.SoldInCalifornia.yes,   # part of every play since 2025-04-08
}


def today() -> str:
    return datetime.now(UTC).date().isoformat()


def draw_days(mask: str) -> list[contract.DrawDay]:
    """A version's Y or N for each day of the week, Monday first."""
    return [day for day, drawn in zip(contract.DrawDay, mask, strict=True) if drawn == "Y"]


def summary(v: Version) -> contract.Summary:
    return contract.Summary(
        game=v.game_id, name=v.name, first_draw=v.first_draw.isoformat(), price=v.price, white_max=v.white_max,
        special_max=v.special_max, draw_days=draw_days(v.draw_days), source=v.source, read_on=v.read_on.isoformat())


def tier(v: Version, t: Tier) -> contract.Tier:
    return contract.Tier(
        rank=t.rank, white=t.white, special=t.special, odds=odds.one_in(v.white_max, v.special_max, t.white, t.special),
        prize=UNSET if t.prize is None else t.prize)


def option(o: Option) -> contract.Option:
    return contract.Option(
        option=o.option_id, price=o.price, included=o.price == 0,
        assigned=contract.Assigned.draw if o.drawn else contract.Assigned.play,
        sold_in_california=SOLD_IN_CALIFORNIA.get(o.option_id, contract.SoldInCalifornia.not_confirmed),
        match5_prize=UNSET if o.match5_prize is None else o.match5_prize,
        ten_x_max_jackpot=UNSET if o.ten_x_max_jackpot is None else o.ten_x_max_jackpot,
        values=[contract.OptionValue(multiplier=x.multiplier, weight=x.weight, conditional=x.conditional)
                for x in o.values])


def game(v: Version) -> contract.Game:
    return contract.Game(
        game=v.game_id, name=v.name, first_draw=v.first_draw.isoformat(), price=v.price, white_max=v.white_max,
        special_max=v.special_max, draw_days=draw_days(v.draw_days), source=v.source, read_on=v.read_on.isoformat(),
        prizes_apply=PRIZES_APPLY, tiers=[tier(v, t) for t in v.tiers], options=[option(o) for o in v.options],
        annuity=contract.Annuity(payments=v.annuity_payments, rise_percent=v.annuity_rise_percent,
                                 round_to=v.annuity_round))


class Api:
    def __init__(self, rules: Callable[[], Rules], today: Callable[[], str] = today) -> None:
        self.rules = rules
        self.today = today
        self.contract = Contract(CONTRACT_FILE)

    async def list_games(self, request: Request) -> Response:
        in_force = self.rules().games(self.today())
        return web.answer(contract.Games(games=[summary(v) for v in in_force]), headers=CACHED)

    async def get_game(self, request: Request) -> Response:
        game_id = self.contract.param("game", "GameId", request.path_params["game"])
        q = self.contract.query(contract.GameQuery, request.scope["query_string"])
        version = self.rules().in_force(game_id, self.today() if q.on is UNSET else q.on)
        if version is None:
            return web.error(404, "no such game, or no rules entered for that day")
        return web.answer(game(version), headers=CACHED)

    def application(self) -> Starlette:
        return web.application([
            Route("/games", web.guarded(self.list_games), methods=["GET"]),
            Route("/games/{game}", web.guarded(self.get_game), methods=["GET"]),
        ])
