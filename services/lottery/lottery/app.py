"""The routes (contracts/lottery/, ADR 0025 section 4), all public: the
gateway forwards them with no token, and the service reads none. Every
other path and method answers 401 (namuroh.web). An answer is built from the
generated types, so a changed contract fails the type check."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from msgspec import UNSET, Struct, UnsetType
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from namuroh import log, web
from namuroh.check import BadRequest, Contract

from . import annuity, contract, odds, tax, value
from .clock import written
from .db import Jackpot
from .rules import Option, Rules, Tier, Version

CONTRACT_FILE = Path(__file__).with_name("contract.json")
# The answers change only with the rules, the current jackpots once a day, and
# the tax year on January 1.
CACHED = {"Cache-Control": "public, max-age=300"}
# But a cache keeps an answer beside its request's address, and a visitor's
# other income is in that address (ADR 0026, section 2).
NOT_CACHED = {"Cache-Control": "no-store"}
# California pays every tier below the jackpot from a pool, so the rules'
# national fixed prizes hold elsewhere (ADR 0025, sections 1 and 3).
PRIZES_APPLY = "outside California"
# Where GET /current's jackpots come from, to show beside them.
SOURCE = "California Lottery"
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


# An answer's precision. An amount is to the cent, as money is. An average is
# to a millionth of a dollar: the smallest tier returns little more than a
# tenth of a cent for each dollar. A chance is to 6 significant digits, so a
# small one isn't 0. More digits would say nothing: the jackpot and the
# tickets are estimates.


def cents(amount: float) -> float:
    return round(amount, 2)


def average(amount: float) -> float:
    return round(amount, 6)


def chance(x: float) -> float:
    return float(f"{x:.6g}")


def returns(a: value.Amount, price: int) -> contract.Return:
    each = a.per(price)
    return contract.Return(
        before_tax=average(a.before_tax), after_tax=average(a.after_tax),
        per_dollar_before_tax=average(each.before_tax), per_dollar_after_tax=average(each.after_tax))


def value_tier(v: Version, t: Tier, a: value.Amount, price: int) -> contract.ValueTier:
    shown = tier(v, t)
    return contract.ValueTier(
        rank=shown.rank, white=shown.white, special=shown.special, odds=shown.odds, prize=shown.prize,
        returns=returns(a, price))


def cash_from(cash: int | UnsetType) -> contract.CashFrom:
    return contract.CashFrom.computed if cash is UNSET else contract.CashFrom.given


def value_answer(play: value.Play, q: contract.ValueQuery) -> contract.Value:
    v = play.version
    got = value.value(play, q.jackpot, None if q.cash is UNSET else q.cash)
    drawn, estimate = got.others, got.others.estimate
    return contract.Value(
        game=v.game_id, name=v.name, first_draw=v.first_draw.isoformat(), prizes_apply=PRIZES_APPLY,
        jackpot=got.jackpot, cash=cents(got.cash), cash_from=cash_from(q.cash),
        rate=play.rate_percent if q.cash is UNSET else UNSET, price=got.price, option=q.option,
        tax_year=got.tax_year, filing=defaulted(q.filing),
        tickets=drawn.tickets, tickets_from=contract.TicketsFrom(drawn.tickets_from),
        tickets_low=UNSET if estimate is None else estimate.low,
        tickets_high=UNSET if estimate is None else estimate.high,
        fitted_from=UNSET if estimate is None else estimate.fitted_from.isoformat(),
        fitted_to=UNSET if estimate is None else estimate.fitted_to.isoformat(),
        fitted_jackpot_max=UNSET if estimate is None else estimate.fitted_jackpot_max,
        other_winners=chance(drawn.other_winners), shared_chance=chance(drawn.shared_chance),
        tiers=[value_tier(v, v.tiers[0], got.jackpot_value, got.price),
               *(value_tier(v, t.tier, t.value, got.price) for t in got.tiers)],
        set_prizes=returns(got.set_prizes, got.price), total=returns(got.total, got.price))


def current_game(play: value.Play, j: Jackpot) -> contract.CurrentGame | None:
    """A card's figures: value_answer's own, at the draw's jackpot and cash
    value. None under rules with no sales model: with no other tickets the
    return is too high, and a card has no tickets_from to say so."""
    v = play.version
    got = value.value(play, j.jackpot, j.cash)
    if got.others.tickets_from == "none":
        return None
    return contract.CurrentGame(
        game=v.game_id, name=v.name, price=got.price, prizes_apply=PRIZES_APPLY, tax_year=got.tax_year,
        tickets=got.others.tickets, jackpot=j.jackpot, cash=j.cash, draw_date=j.draw_date.isoformat(),
        closes_at=written(j.closes_ms), as_of=written(j.fetched_ms), small=returns(got.set_prizes, got.price),
        jackpot_part=returns(got.jackpot_value, got.price), total=returns(got.total, got.price))


def curve_answer(play: value.Play, q: contract.CurveQuery, low: int, high: int) -> contract.Curve:
    v = play.version
    got = value.curve(play, low, high, defaulted(q.points))
    model = v.sales if play.tickets is None else None
    return contract.Curve(
        game=v.game_id, name=v.name, first_draw=v.first_draw.isoformat(), prizes_apply=PRIZES_APPLY,
        rate=play.rate_percent, price=got.price, option=q.option, tax_year=got.tax_year, filing=defaulted(q.filing),
        tickets_from=contract.TicketsFrom(got.points[0].others.tickets_from),
        fitted_from=UNSET if model is None else model.fitted_from.isoformat(),
        fitted_to=UNSET if model is None else model.fitted_to.isoformat(),
        fitted_jackpot_max=UNSET if got.fitted_jackpot_max is None else got.fitted_jackpot_max,
        points=[contract.CurvePoint(
            jackpot=p.jackpot, tickets=p.others.tickets, shared_chance=chance(p.others.shared_chance),
            per_dollar_before_tax=average(p.per_dollar.before_tax),
            per_dollar_after_tax=average(p.per_dollar.after_tax)) for p in got.points],
        break_even_before_tax=UNSET if got.break_even_before_tax is None else got.break_even_before_tax,
        break_even_after_tax=UNSET if got.break_even_after_tax is None else got.break_even_after_tax)


def payout_answer(v: Version, taxes: tax.Taxes, q: contract.PayoutQuery) -> contract.Payout:
    rate = float(defaulted(q.rate))
    cash = annuity.cash_value(v, q.jackpot, rate) if q.cash is UNSET else q.cash
    got = annuity.payout(v, taxes, q.jackpot, None if q.cash is UNSET else q.cash, rate, defaulted(q.winners))
    # Each net is its gross less its tax as both are shown, so the three agree
    # to the cent.
    gross, owed, owed_yearly = cents(got.cash), cents(got.cash_tax), cents(sum(p.tax for p in got.payments))
    return contract.Payout(
        game=v.game_id, name=v.name, first_draw=v.first_draw.isoformat(), jackpot=q.jackpot, cash=cents(cash),
        cash_from=cash_from(q.cash), winners=got.winners, rate=rate, tax_year=got.tax_year, filing=defaulted(q.filing),
        lump_sum=contract.LumpSum(gross=gross, tax=owed, net=cents(gross - owed)),
        annuity=contract.YearlyPayments(
            gross=got.share, tax=owed_yearly, net=cents(got.share - owed_yearly),
            present_value=cents(got.present_value), net_present_value=cents(got.net_present_value),
            payments=[contract.Payment(number=p.number, gross=p.gross, tax=cents(p.tax),
                                       net=cents(p.gross - cents(p.tax))) for p in got.payments]),
        equal_rate=UNSET if got.equal_rate is None else round(got.equal_rate, 4))


# The parameters.


def defaulted[T](given: T | UnsetType) -> T:
    """A parameter whose schema has a default, which the generated type fills
    in, but whose annotation still allows none."""
    if given is UNSET:
        raise TypeError("the contract gives this parameter no default")
    return given


def in_order(low: str, least: int | UnsetType, high: str, most: int) -> None:
    """x-namuroh-at-most (ADR 0008), for the values in effect. No schema can
    compare two parameters."""
    if least is not UNSET and least > most:
        raise BadRequest(low, f"at most {high}", f"{low}: the value is above {high}")


def cached(income: int | UnsetType) -> dict[str, str]:
    return NOT_CACHED if defaulted(income) else CACHED


def no_rules() -> Response:
    return web.error(404, "no such game, or no rules entered for that day")


def no_jackpots() -> tuple[Jackpot, ...]:
    return ()


class Api:
    def __init__(self, rules: Callable[[], Rules], jackpots: Callable[[], tuple[Jackpot, ...] | None] = no_jackpots,
                 today: Callable[[], str] = today) -> None:
        self.rules = rules
        self.jackpots = jackpots   # None while the table hasn't been read
        self.today = today
        self.contract = Contract(CONTRACT_FILE)
        self.left_out: set[int] = set()   # versions logged by list_current, once each

    async def list_games(self, request: Request) -> Response:
        in_force = self.rules().games(self.today())
        return web.answer(contract.Games(games=[summary(v) for v in in_force]), headers=CACHED)

    async def list_current(self, request: Request) -> Response:
        """Each game's current jackpot, valued as GET /games/{game}/value
        values it by default on the draw's day, under that day's rules and
        tax year."""
        jackpots = self.jackpots()
        if jackpots is None:   # not an empty list, which a cache would keep
            return web.error(503, "the database is unavailable")
        games = []
        for j in jackpots:
            on = j.draw_date.isoformat()
            version = self.in_force(j.game_id, on)
            if version is None:
                continue
            shown = current_game(self.play(version, contract.ValueQuery(on=on, jackpot=j.jackpot, cash=j.cash)), j)
            if shown is not None:
                games.append(shown)
            elif version.version_id not in self.left_out:
                self.left_out.add(version.version_id)
                log.warn("a game has no current jackpot until its rules have a sales model", game=version.game_id,
                         first_draw=version.first_draw.isoformat())
        games.sort(key=lambda g: g.name)
        return web.answer(contract.Current(source=SOURCE, games=games), headers=CACHED)

    async def get_game(self, request: Request) -> Response:
        game_id, q = self.asked(request, contract.GameQuery)
        version = self.in_force(game_id, q.on)
        return no_rules() if version is None else web.answer(game(version), headers=CACHED)

    # The three calculations run on the event loop: the contract's limits
    # bound them, under ADR 0025's 20 ms (README.md, "The calculations").

    async def get_value(self, request: Request) -> Response:
        game_id, q = self.asked(request, contract.ValueQuery)
        in_order("cash", q.cash, "jackpot", q.jackpot)
        version = self.in_force(game_id, q.on)
        if version is None:
            return no_rules()
        return web.answer(value_answer(self.play(version, q), q), headers=cached(q.income))

    async def get_curve(self, request: Request) -> Response:
        game_id, q = self.asked(request, contract.CurveQuery)
        low, high = defaulted(q.min_jackpot), defaulted(q.max_jackpot)
        in_order("min_jackpot", low, "max_jackpot", high)
        version = self.in_force(game_id, q.on)
        if version is None:
            return no_rules()
        return web.answer(curve_answer(self.play(version, q), q, low, high), headers=cached(q.income))

    async def get_payout(self, request: Request) -> Response:
        game_id, q = self.asked(request, contract.PayoutQuery)
        in_order("cash", q.cash, "jackpot", q.jackpot)
        version = self.in_force(game_id, q.on)
        if version is None:
            return no_rules()
        return web.answer(payout_answer(version, self.taxes(q), q), headers=cached(q.income))

    def asked[S: Struct](self, request: Request, shape: type[S]) -> tuple[str, S]:
        """The game's ID and the query, each checked against the contract."""
        game_id = self.contract.param("game", "GameId", request.path_params["game"])
        return game_id, self.contract.query(shape, request.scope["query_string"])

    def day(self, on: str | UnsetType) -> str:
        """The draw's day, written YYYY-MM-DD: today, in UTC, by default."""
        return self.today() if on is UNSET else on

    def in_force(self, game_id: str, on: str | UnsetType) -> Version | None:
        return self.rules().in_force(game_id, self.day(on))

    def taxes(self, q: contract.ValueQuery | contract.CurveQuery | contract.PayoutQuery) -> tax.Taxes:
        year = int(self.day(q.on)[:4])
        return tax.Taxes(tax.in_use(self.rules().tax_years, defaulted(q.filing), year), defaulted(q.income))

    def play(self, version: Version, q: contract.ValueQuery | contract.CurveQuery) -> value.Play:
        try:
            chosen = value.chosen(version, None if q.option is UNSET else q.option)
        except value.NoSuchOption:
            raise BadRequest("option", "offered", "option: the rules in force don't offer it") from None
        return value.Play(version, chosen, self.taxes(q), float(defaulted(q.rate)),
                          None if q.tickets is UNSET else q.tickets)

    def application(self) -> Starlette:
        return web.application([
            Route("/current", web.guarded(self.list_current), methods=["GET"]),
            Route("/games", web.guarded(self.list_games), methods=["GET"]),
            Route("/games/{game}", web.guarded(self.get_game), methods=["GET"]),
            Route("/games/{game}/value", web.guarded(self.get_value), methods=["GET"]),
            Route("/games/{game}/curve", web.guarded(self.get_curve), methods=["GET"]),
            Route("/games/{game}/payout", web.guarded(self.get_payout), methods=["GET"]),
        ])
