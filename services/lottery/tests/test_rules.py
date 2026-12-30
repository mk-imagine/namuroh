"""The rules and their cache (lottery.rules)."""

import asyncio
import json
from datetime import date
from typing import Any

import oracledb
import pytest
import rows

from lottery.contract import Filing
from lottery.db import Tables
from lottery.rules import BadRules, Cache, build
from namuroh.db import Unavailable


def test_builds_the_rules() -> None:
    rules = build(rows.tables())
    assert [(v.game_id, v.version_id) for v in rules.versions] == [
        ("mega-millions", 3), ("mega-millions", 4), ("powerball", 1), ("powerball", 2)]
    for v in rules.versions:
        assert [t.rank for t in v.tiers] == list(range(1, 10))
        assert v.tiers[0].prize is None and v.tiers[0].white == 5 and v.tiers[0].special
        assert [t.prize for t in v.tiers[1:]] == list(rows.PRIZES[v.version_id])
        for o in v.options:
            assert [x.multiplier for x in o.values] == sorted(x.multiplier for x in o.values)
    power_play = rules.versions[3].options[0]
    assert (power_play.price, power_play.match5_prize, power_play.ten_x_max_jackpot) == (1, 2_000_000, 150_000_000)
    assert [x.conditional for x in power_play.values] == [False, False, False, False, True]


def test_keeps_the_tax_tables_and_the_newest_sales_model() -> None:
    rules = build(rows.tables())
    assert [(y.tax_year, y.filing, y.standard) for y in rules.tax_years] == [
        (2026, "joint", 32_000), (2026, "single", 16_000)]
    assert [[(b.lower, b.rate_percent) for b in y.brackets] for y in rules.tax_years] == [
        [(0, 10.0), (24_000, 12.0)], [(0, 10.0), (12_000, 12.0)]]
    sales = {v.version_id: v.sales for v in rules.versions}
    assert sales[1] is None and sales[3] is None and sales[4] is None
    newest = sales[2]
    assert newest is not None
    assert (newest.fitted_to, newest.base_tickets, newest.largest_jackpot) == (
        date(2026, 12, 1), 9_000_000, 2_000_000_000)


@pytest.mark.parametrize("game, on, version", [
    ("powerball", "2015-10-06", None),
    ("powerball", "2015-10-07", 1),
    ("powerball", "2021-08-22", 1),
    ("powerball", "2021-08-23", 2),
    ("powerball", "9999-12-31", 2),
    ("mega-millions", "2025-04-07", 3),
    ("mega-millions", "2025-04-08", 4),
    ("powerball", "0000-01-01", None),   # a day Python's date can't hold
    ("powerbal", "2026-12-19", None),
])
def test_the_version_in_force(game: str, on: str, version: int | None) -> None:
    v = build(rows.tables()).in_force(game, on)
    assert (v and v.version_id) == version


def test_the_games_on_a_day_are_by_name() -> None:
    rules = build(rows.tables())
    assert [(v.name, v.version_id) for v in rules.games("2026-12-19")] == [("Mega Millions", 4), ("Powerball", 2)]
    assert [v.name for v in rules.games("2016-01-01")] == ["Powerball"]
    assert rules.games("2000-01-01") == []


def of(table: str, filing: str) -> list[tuple[Any, ...]]:
    """A tax table's rows for one filing status."""
    return [row for row in rows.ROWS[table] if row[1] == filing]


def without_jackpot() -> list[tuple[Any, ...]]:
    return [t for t in rows.ROWS["tiers"] if not (t[0] == 4 and t[3] == 1)]


@pytest.mark.parametrize("changes, why", [
    ({"rule_versions": []}, "no rule version"),
    ({"tiers": []}, "no jackpot tier"),
    ({"tiers": without_jackpot()}, "version 4 has no jackpot tier"),
    ({"option_values": []}, "no multipliers"),
    ({"tiers": [*without_jackpot(), (4, 5, 1, 1, 150)]}, "150 cents"),
    ({"tax_brackets": of("tax_brackets", "joint")}, "2026's single tax has no brackets"),
    ({"tax_brackets": [*of("tax_brackets", "joint"), (2026, "single", 1_200_000, 12.0)]},
     "2026's single tax brackets start at 12000, not 0"),
    # One for each filing status the contract takes.
    *(({"tax_years": [y for y in rows.ROWS["tax_years"] if y[1] != filing]}, f"no tax year is entered for {filing}")
      for filing in Filing),
])
def test_refuses_rows_it_cannot_serve(changes: dict[str, list[tuple[Any, ...]]], why: str) -> None:
    with pytest.raises(BadRules, match=why):
        build(rows.tables(**changes))


class Reads:
    """A database's reads, one after another: tables, or a failure."""

    def __init__(self, *results: Tables | Exception) -> None:
        self.results = list(results)
        self.count = 0

    async def __call__(self) -> Tables:
        self.count += 1
        got = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        if isinstance(got, Exception):
            raise got
        return got


FAILURES = [
    Unavailable("ORA-02391"),
    oracledb.DatabaseError("ORA-00942"),
    TimeoutError("SECRET"),
]


@pytest.mark.parametrize("failure", FAILURES, ids=lambda e: type(e).__name__)
def test_a_failed_refresh_keeps_the_last_good_copy(failure: Exception) -> None:
    async def run() -> None:
        cache = Cache(Reads(rows.tables(), failure))
        assert await cache.refresh()
        good = cache.rules
        assert not await cache.refresh()
        assert cache.rules is good

    asyncio.run(run())


def test_a_refresh_with_bad_rows_keeps_the_last_good_copy(capsys: pytest.CaptureFixture[str]) -> None:
    async def run() -> None:
        cache = Cache(Reads(rows.tables(), rows.tables(rule_versions=[])))
        assert await cache.refresh()
        assert not await cache.refresh()
        assert len(cache.rules.versions) == 4

    asyncio.run(run())
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert [(x["level"], x["msg"]) for x in lines] == [
        ("INFO", "rules read"), ("ERROR", "rules refused; the last good copy stays")]


def test_a_refresh_serves_a_new_version() -> None:
    async def run() -> None:
        older = [v for v in rows.ROWS["rule_versions"] if v[0] != 4]
        reads = Reads(rows.tables(rule_versions=older), rows.tables())
        cache = Cache(reads)
        assert await cache.load()
        keeping = asyncio.create_task(cache.keep(every=0.01))
        before = cache.rules.in_force("mega-millions", "2026-12-19")
        assert before is not None and before.version_id == 3
        async with asyncio.timeout(5):
            while reads.count < 3:
                await asyncio.sleep(0.01)
        after = cache.rules.in_force("mega-millions", "2026-12-19")
        assert after is not None and after.version_id == 4
        keeping.cancel()

    asyncio.run(run())


def test_an_unchanged_refresh_logs_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    async def run() -> None:
        cache = Cache(Reads(rows.tables(), rows.tables()))
        await cache.refresh()
        await cache.refresh()

    asyncio.run(run())
    assert len(capsys.readouterr().out.splitlines()) == 1


def test_the_first_read_is_tried_again() -> None:
    reads = Reads(Unavailable("ORA-12516"), Unavailable("ORA-12516"), rows.tables())
    assert asyncio.run(Cache(reads).load(within=5, every=0.01))
    assert reads.count == 3


def test_the_first_read_gives_up_in_time() -> None:
    reads = Reads(Unavailable("ORA-12516"))
    assert not asyncio.run(Cache(reads).load(within=0.1, every=0.01))


def test_a_first_read_that_hangs_gives_up_in_time() -> None:
    async def hangs() -> Tables:
        await asyncio.sleep(60)
        raise AssertionError

    assert not asyncio.run(Cache(hangs).load(within=0.1, every=0.01))


def test_there_are_no_rules_before_the_first_read() -> None:
    with pytest.raises(RuntimeError):
        _ = Cache(Reads(rows.tables())).rules
