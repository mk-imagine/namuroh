"""The service's database: two pools as its one runtime user, svc_lottery_app
(ADR 0010), and the read of its rules. The larger pool is for requests, the
other, of one session, for background work: the rules' refresh, and slice 3's
job. No request takes a session in this slice.

The rules are eight tables, each row read as the type its columns have here;
the select lists are these types' fields, in order."""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass
from datetime import datetime

import msgspec
import oracledb

from namuroh import db

from .config import Config

CALL_TIMEOUT = 10_000   # milliseconds for one round trip, so a read can't hang
CLOSE_WITHIN = 2        # seconds


class Row(msgspec.Struct, frozen=True, array_like=True):
    """A row, from the driver's tuple."""


class GameRow(Row, frozen=True):
    game_id: str
    name: str


class VersionRow(Row, frozen=True):
    version_id: int
    game_id: str
    first_draw: datetime
    price_cents: int
    white_max: int
    special_max: int
    draw_days: str
    annuity_payments: int
    annuity_rise_pct: float
    annuity_round: int
    source: str
    read_on: datetime


class TierRow(Row, frozen=True):
    version_id: int
    white: int
    special: int
    rank: int
    prize_cents: int | None


class OptionRow(Row, frozen=True):
    version_id: int
    option_id: str
    price_cents: int
    drawn: str
    match5_cents: int | None
    ten_x_max_cents: int | None


class OptionValueRow(Row, frozen=True):
    version_id: int
    option_id: str
    multiplier: int
    weight: int
    conditional: str


class TaxYearRow(Row, frozen=True):
    tax_year: int
    filing: str
    standard_cents: int
    source: str
    read_on: datetime


class TaxBracketRow(Row, frozen=True):
    tax_year: int
    filing: str
    lower_cents: int
    rate_pct: float


class SalesModelRow(Row, frozen=True):
    version_id: int
    fitted_to: datetime
    fitted_from: datetime
    draws: int
    base_tickets: int
    growth: float
    low_factor: float
    high_factor: float
    largest_jackpot_cents: int
    source: str
    read_on: datetime


@dataclass(frozen=True)
class Tables:
    """Every row of the rules, as of one moment."""

    games: list[GameRow]
    rule_versions: list[VersionRow]
    tiers: list[TierRow]
    options: list[OptionRow]
    option_values: list[OptionValueRow]
    tax_years: list[TaxYearRow]
    tax_brackets: list[TaxBracketRow]
    sales_models: list[SalesModelRow]


class Database:
    """Created where the event loop runs."""

    def __init__(self, cfg: Config) -> None:
        self.schema = cfg.schema
        self.requests = db.create(cfg.database, cfg.pool_max - 1)
        self.background = db.create(cfg.database, 1)

    async def read(self) -> Tables:
        """The rules, on the background pool's session, in one read-only
        transaction: every table as of its start, so a version entered
        meanwhile is seen whole at the next read, or not at all."""
        conn = await db.acquire(self.background)
        async with conn:
            conn.call_timeout = CALL_TIMEOUT
            await conn.execute("set transaction read only")
            return Tables(
                games=await self._rows(conn, "games", GameRow),
                rule_versions=await self._rows(conn, "rule_versions", VersionRow),
                tiers=await self._rows(conn, "tiers", TierRow),
                options=await self._rows(conn, "options", OptionRow),
                option_values=await self._rows(conn, "option_values", OptionValueRow),
                tax_years=await self._rows(conn, "tax_years", TaxYearRow),
                tax_brackets=await self._rows(conn, "tax_brackets", TaxBracketRow),
                sales_models=await self._rows(conn, "sales_models", SalesModelRow),
            )

    async def _rows[R: Row](self, conn: oracledb.AsyncConnection, table: str, kind: type[R]) -> list[R]:
        # The driver's rows are untyped; this is the one place they get a type.
        rows = await conn.fetchall(f"select {', '.join(kind.__struct_fields__)} from {self.schema}.{table}")
        return msgspec.convert(rows, list[kind])  # type: ignore[valid-type]

    async def close(self) -> None:
        for pool in (self.requests, self.background):
            with contextlib.suppress(oracledb.Error, TimeoutError):
                async with asyncio.timeout(CLOSE_WITHIN):
                    await pool.close(force=True)
