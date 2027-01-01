"""The service's database: two pools as its one runtime user, svc_lottery_app
(ADR 0010), the read of its rules, and what its job reads and writes. The
larger pool is for requests, the other, of one session, for background work:
the rules' refresh, and the job. No request takes a session yet.

The rules are eight tables, each row read as the type its columns have here;
the select lists are these types' fields, in order. The job's two are
feed_state, one row, which every write locks first, and jackpots."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime

import msgspec
import oracledb

from namuroh import db

from .config import Config

CALL_TIMEOUT = 10_000   # milliseconds for one round trip, so a read can't hang
CLOSE_WITHIN = 2        # seconds
SOURCE = "calottery"    # feed_state's one row (svc_lottery/042)
LONGEST = 400           # characters of a reason, as feed_state holds one


class Locked(Exception):
    """Another instance, or feed-clear, holds feed_state's row."""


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


class FeedRow(Row, frozen=True):
    """feed_state's row (svc_lottery/041)."""

    tried_ms: int | None = None
    checked_ms: int | None = None
    failures: int = 0
    last_error: str | None = None
    stopped_ms: int | None = None
    stopped_why: str | None = None


class JackpotRow(Row, frozen=True):
    game_id: str
    draw_date: datetime
    version_id: int
    jackpot_cents: int
    cash_cents: int
    closes_ms: int
    fetched_ms: int


@dataclass(frozen=True)
class Jackpot:
    """A draw's advertised jackpot and its cash value, in whole dollars, as
    the source last gave them before the draw."""

    game_id: str
    draw_date: date
    version_id: int
    jackpot: int
    cash: int
    closes_ms: int
    fetched_ms: int


@dataclass(frozen=True)
class Feed:
    """What the job knows, as of one moment: the state row, and each game's
    current jackpot, the one last read."""

    state: FeedRow
    jackpots: tuple[Jackpot, ...]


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

    async def feed(self) -> Feed:
        conn = await db.acquire(self.background)
        async with conn:
            conn.call_timeout = CALL_TIMEOUT
            await conn.execute("set transaction read only")
            return await self._feed(conn)

    async def claim(self, now_ms: int, due_ms: int) -> bool:
        """Takes the run that was due at due_ms, if no other instance has and
        the job isn't stopped: tried_ms is stored, and committed, before the
        run's first request, so nothing that follows makes it ask again."""
        async with self._changing() as (conn, was):
            if was.stopped_ms is not None or (was.tried_ms is not None and was.tried_ms >= due_ms):
                return False
            await self._store(conn, msgspec.structs.replace(was, tried_ms=now_ms))
            return True

    async def write(self, jackpots: Sequence[Jackpot], *, checked_ms: int | None = None, failed: str | None = None,
                    stopped_ms: int | None = None, stopped_why: str | None = None) -> Feed:
        """What a run found, whole or not at all. checked_ms is None for one
        that didn't read every game's; `failed` says why it failed, if it did.
        A stop already stored stays: only clear() ends one."""
        async with self._changing() as (conn, was):
            for j in jackpots:
                await self._keep(conn, j)
            if was.stopped_ms is not None:
                stopped_ms, stopped_why = was.stopped_ms, was.stopped_why
            await self._store(conn, FeedRow(
                tried_ms=was.tried_ms, checked_ms=was.checked_ms if checked_ms is None else checked_ms,
                failures=0 if failed is None else was.failures + 1, last_error=failed and failed[:LONGEST],
                stopped_ms=stopped_ms, stopped_why=stopped_why and stopped_why[:LONGEST]))
            return await self._feed(conn)

    async def clear(self) -> FeedRow:
        """Ends a stop, if there is one. What the row was."""
        async with self._changing() as (conn, was):
            await self._store(conn, msgspec.structs.replace(was, stopped_ms=None, stopped_why=None))
            return was

    @contextlib.asynccontextmanager
    async def _changing(self) -> AsyncIterator[tuple[oracledb.AsyncConnection, FeedRow]]:
        """A transaction that holds the state row from its start, and commits
        at its end. Raises Locked at once when another has it."""
        conn = await db.acquire(self.background)
        async with conn:
            conn.call_timeout = CALL_TIMEOUT
            try:
                was = await self._state(conn, " for update nowait")
            except oracledb.Error as e:
                if db.code(e) == "ORA-00054":
                    raise Locked from None
                raise
            yield conn, was
            await conn.commit()

    async def _feed(self, conn: oracledb.AsyncConnection) -> Feed:
        rows = await conn.fetchall(f"""
            select {', '.join(JackpotRow.__struct_fields__)}
            from (select j.*, row_number() over (partition by game_id order by fetched_ms desc, draw_date desc) as nth
                  from {self.schema}.jackpots j)
            where nth = 1 order by game_id""")
        return Feed(await self._state(conn), tuple(
            Jackpot(r.game_id, r.draw_date.date(), r.version_id, r.jackpot_cents // 100, r.cash_cents // 100,
                    r.closes_ms, r.fetched_ms)
            for r in msgspec.convert(rows, list[JackpotRow])))

    async def _state(self, conn: oracledb.AsyncConnection, then: str = "") -> FeedRow:
        row = await conn.fetchone(
            f"select {', '.join(FeedRow.__struct_fields__)} from {self.schema}.feed_state where source = :source{then}",
            {"source": SOURCE})
        return msgspec.convert(row, FeedRow)

    async def _store(self, conn: oracledb.AsyncConnection, row: FeedRow) -> None:
        fields = row.__struct_fields__
        await conn.execute(
            f"update {self.schema}.feed_state set {', '.join(f'{f} = :{f}' for f in fields)} where source = :source",
            {**{f: getattr(row, f) for f in fields}, "source": SOURCE})

    async def _keep(self, conn: oracledb.AsyncConnection, j: Jackpot) -> None:
        """A draw's row, added or corrected, with its version's bounds, which
        the table's checks read (svc_lottery/043)."""
        bounds = ("version_id", "white_max", "special_max", "first_draw", "draw_days")
        figures = ("jackpot_cents", "cash_cents", "closes_ms", "fetched_ms")
        changed = (*bounds, *figures)
        await conn.execute(f"""
            merge into {self.schema}.jackpots j using (
              select game_id, {', '.join(bounds)}, :draw_date as draw_date, {', '.join(f':{f} as {f}' for f in figures)}
              from {self.schema}.rule_versions where version_id = :version_id and game_id = :game_id) n
            on (j.game_id = n.game_id and j.draw_date = n.draw_date)
            when matched then update set {', '.join(f'j.{c} = n.{c}' for c in changed)}
            when not matched then insert (game_id, draw_date, {', '.join(changed)})
              values (n.game_id, n.draw_date, {', '.join(f'n.{c}' for c in changed)})""", {
            "game_id": j.game_id, "draw_date": j.draw_date, "version_id": j.version_id,
            "jackpot_cents": j.jackpot * 100, "cash_cents": j.cash * 100, "closes_ms": j.closes_ms,
            "fetched_ms": j.fetched_ms})

    async def close(self) -> None:
        for pool in (self.requests, self.background):
            with contextlib.suppress(oracledb.Error, TimeoutError):
                async with asyncio.timeout(CLOSE_WITHIN):
                    await pool.close(force=True)
