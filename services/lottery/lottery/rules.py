"""The games' rules, the tax tables and the sales models, as the service uses
them, and their cache (ADR 0025, section 2): read before the service listens,
then every 10 minutes, keeping the last good copy when a read fails. So no
request needs a session, and a version entered by migration is served within
10 minutes, ahead of its first draw.

Money is in whole dollars here, as in the contract; the tables hold cents."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date

import msgspec
import oracledb

from namuroh import log
from namuroh.db import Unavailable, code

from .contract import Filing
from .db import Tables

REFRESH_EVERY = 600    # seconds
START_WITHIN = 60      # seconds to read them before the service listens
START_EVERY = 2        # seconds between tries at start


class BadRules(Exception):
    """Rows the service can't serve. Says which."""


@dataclass(frozen=True)
class Tier:
    rank: int            # 1 is the jackpot
    white: int
    special: bool
    prize: int | None    # None for the jackpot


@dataclass(frozen=True)
class Value:
    multiplier: int
    weight: int
    conditional: bool


@dataclass(frozen=True)
class Option:
    option_id: str
    price: int
    drawn: bool                       # one multiplier for the draw, or each play its own
    match5_prize: int | None
    ten_x_max_jackpot: int | None
    values: tuple[Value, ...]         # by multiplier


@dataclass(frozen=True)
class SalesModel:
    """tickets = base_tickets * e^(growth * the jackpot in billions)."""

    fitted_from: date
    fitted_to: date
    draws: int
    base_tickets: int
    growth: float
    low_factor: float
    high_factor: float
    largest_jackpot: int
    source: str
    read_on: date


@dataclass(frozen=True)
class Version:
    """A game's rules from first_draw until its next version's."""

    version_id: int
    game_id: str
    name: str
    first_draw: date
    price: int
    white_max: int
    special_max: int
    draw_days: str                    # Y or N a day, Monday first
    annuity_payments: int
    annuity_rise_percent: float
    annuity_round: int
    source: str
    read_on: date
    tiers: tuple[Tier, ...]           # by rank
    options: tuple[Option, ...]       # by ID
    sales: SalesModel | None          # the newest fitted


@dataclass(frozen=True)
class Bracket:
    lower: int           # the taxable income it starts at
    rate_percent: float


@dataclass(frozen=True)
class TaxYear:
    tax_year: int
    filing: str
    standard: int
    source: str
    read_on: date
    brackets: tuple[Bracket, ...]     # from the lowest


@dataclass(frozen=True)
class Rules:
    versions: tuple[Version, ...]     # by game, then first draw
    tax_years: tuple[TaxYear, ...]    # by year, then filing
    sales_models: int                 # how many were read

    def in_force(self, game_id: str, on: str) -> Version | None:
        """The game's version in force on a day, written YYYY-MM-DD: its
        latest first draw on or before it. Compared as text, which sorts as
        the days do: the contract's dates may name the year 0000, which
        Python's date can't hold."""
        found = [v for v in self.versions if v.game_id == game_id and v.first_draw.isoformat() <= on]
        return found[-1] if found else None

    def games(self, on: str) -> list[Version]:
        """Each game's version in force on a day, by the game's name."""
        ids = {v.game_id for v in self.versions}
        return sorted((v for g in ids if (v := self.in_force(g, on)) is not None), key=lambda v: v.name)


def _dollars(cents: int, what: str) -> int:
    """The contract's amounts are whole dollars, so its rows must be."""
    if cents % 100:
        raise BadRules(f"{what} is {cents} cents, not whole dollars")
    return cents // 100


def _dollars_or_none(cents: int | None, what: str) -> int | None:
    return None if cents is None else _dollars(cents, what)


def build(tables: Tables) -> Rules:
    """The rows as rules. Refuses a set the service couldn't answer from: no
    version at all, a version without its jackpot, a tax year whose brackets
    leave income untaxed, or a filing status the contract takes with no tax
    year."""
    names = {g.game_id: g.name for g in tables.games}

    values: defaultdict[tuple[int, str], list[Value]] = defaultdict(list)
    for x in tables.option_values:
        values[x.version_id, x.option_id].append(Value(x.multiplier, x.weight, x.conditional == "Y"))

    options: defaultdict[int, list[Option]] = defaultdict(list)
    for o in tables.options:
        what = f"version {o.version_id}'s {o.option_id}"
        if not values[o.version_id, o.option_id]:
            raise BadRules(f"{what} has no multipliers")
        options[o.version_id].append(Option(
            option_id=o.option_id, price=_dollars(o.price_cents, f"{what} price"), drawn=o.drawn == "Y",
            match5_prize=_dollars_or_none(o.match5_cents, f"{what} Match 5"),
            ten_x_max_jackpot=_dollars_or_none(o.ten_x_max_cents, f"{what} 10X limit"),
            values=tuple(sorted(values[o.version_id, o.option_id], key=lambda v: v.multiplier))))

    tiers: defaultdict[int, list[Tier]] = defaultdict(list)
    for t in tables.tiers:
        prize = _dollars_or_none(t.prize_cents, f"version {t.version_id}'s prize of rank {t.rank}")
        tiers[t.version_id].append(Tier(t.rank, t.white, t.special == 1, prize))

    models: dict[int, SalesModel] = {}
    for m in sorted(tables.sales_models, key=lambda m: m.fitted_to):   # the newest last, so it stays
        models[m.version_id] = SalesModel(
            fitted_from=m.fitted_from.date(), fitted_to=m.fitted_to.date(), draws=m.draws,
            base_tickets=m.base_tickets, growth=m.growth, low_factor=m.low_factor, high_factor=m.high_factor,
            largest_jackpot=_dollars(m.largest_jackpot_cents, f"version {m.version_id}'s largest jackpot fitted"),
            source=m.source, read_on=m.read_on.date())

    versions = []
    for r in sorted(tables.rule_versions, key=lambda r: (r.game_id, r.first_draw)):
        ranked = tuple(sorted(tiers[r.version_id], key=lambda t: t.rank))
        if not ranked or ranked[0].prize is not None:
            raise BadRules(f"version {r.version_id} has no jackpot tier")
        versions.append(Version(
            version_id=r.version_id, game_id=r.game_id, name=names[r.game_id], first_draw=r.first_draw.date(),
            price=_dollars(r.price_cents, f"version {r.version_id}'s price"),
            white_max=r.white_max, special_max=r.special_max, draw_days=r.draw_days,
            annuity_payments=r.annuity_payments, annuity_rise_percent=r.annuity_rise_pct,
            annuity_round=r.annuity_round, source=r.source, read_on=r.read_on.date(), tiers=ranked,
            options=tuple(sorted(options[r.version_id], key=lambda o: o.option_id)), sales=models.get(r.version_id)))
    if not versions:
        raise BadRules("no rule version is entered")

    brackets: defaultdict[tuple[int, str], list[Bracket]] = defaultdict(list)
    for b in tables.tax_brackets:
        lower = _dollars(b.lower_cents, f"a {b.tax_year} {b.filing} bracket")
        brackets[b.tax_year, b.filing].append(Bracket(lower, b.rate_pct))
    tax_years = []
    for y in sorted(tables.tax_years, key=lambda y: (y.tax_year, y.filing)):
        rising = tuple(sorted(brackets[y.tax_year, y.filing], key=lambda b: b.lower))
        # Income below the lowest bracket would be taxed at nothing, silently.
        if not rising:
            raise BadRules(f"{y.tax_year}'s {y.filing} tax has no brackets")
        if rising[0].lower != 0:
            raise BadRules(f"{y.tax_year}'s {y.filing} tax brackets start at {rising[0].lower}, not 0")
        tax_years.append(TaxYear(
            tax_year=y.tax_year, filing=y.filing,
            standard=_dollars(y.standard_cents, f"{y.tax_year}'s {y.filing} deduction"),
            source=y.source, read_on=y.read_on.date(), brackets=rising))
    for filing in Filing:
        if not any(y.filing == filing for y in tax_years):
            raise BadRules(f"no tax year is entered for {filing}")

    return Rules(tuple(versions), tuple(tax_years), len(tables.sales_models))


class Cache:
    """The last good copy of the rules."""

    def __init__(self, read: Callable[[], Awaitable[Tables]]) -> None:
        self._read = read
        self._rules: Rules | None = None

    @property
    def rules(self) -> Rules:
        if self._rules is None:
            raise RuntimeError("the rules were never read")   # the service listens only once they are
        return self._rules

    async def refresh(self) -> bool:
        """One read. A failure is logged, and changes nothing."""
        try:
            new = build(await self._read())
        except Unavailable:
            return False   # logged where it was refused
        except oracledb.Error as e:
            log.warn("rules not read", error=code(e))
            return False
        except (BadRules, msgspec.ValidationError) as e:
            log.error("rules refused; the last good copy stays", why=str(e))
            return False
        except Exception as e:
            log.error("rules not read", **log.failure(e))
            return False
        if new != self._rules:
            log.info("rules read", versions=len(new.versions), tax_years=len(new.tax_years),
                     sales_models=new.sales_models)
        self._rules = new
        return True

    async def load(self, within: float = START_WITHIN, every: float = START_EVERY) -> bool:
        """The first read, tried again until the time is up."""
        try:
            async with asyncio.timeout(within):
                while not await self.refresh():
                    await asyncio.sleep(every)
        except TimeoutError:
            log.error("the rules couldn't be read", within_seconds=within)
            return False
        return True

    async def keep(self, every: float = REFRESH_EVERY) -> None:
        """The refresh, for as long as the service runs."""
        while True:
            await asyncio.sleep(every)
            await self.refresh()
