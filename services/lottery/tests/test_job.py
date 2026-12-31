"""The stopgap's daily job (lottery.job), over tables in memory. test-db/ runs
it on the real ones."""

import asyncio
import json
from collections.abc import Awaitable, Callable, Iterator, Sequence
from datetime import UTC, date, datetime
from typing import Any

import feeds
import msgspec
import oracledb
import pytest
import rows
from feeds import Reply, Source

from lottery import job as jobs
from lottery.db import Feed, FeedRow, Jackpot, Locked
from lottery.feed import Fetcher
from lottery.job import Job, due
from lottery.rules import build
from namuroh.db import Unavailable

RULES = build(rows.tables())
HOUR = 3_600_000


def ms(*at: int) -> int:
    return int(datetime(*at, tzinfo=UTC).timestamp()) * 1000   # type: ignore[arg-type, misc]


NOW = ms(2026, 12, 30, 12)
OLD = Jackpot("powerball", date(2026, 12, 28), 2, 20_000_000, 9_000_000, ms(2026, 12, 29, 3), ms(2026, 12, 27, 10))


class Memory:
    """The two tables, as db.Database keeps them, and each call."""

    def __init__(self, state: FeedRow | None = None, jackpots: Sequence[Jackpot] = ()) -> None:
        self.state = state or FeedRow()
        self.rows = {j.game_id: j for j in jackpots}
        self.calls: list[str] = []
        self.fails: dict[str, BaseException] = {}   # what a call raises, while it's here
        self.write_waits = 0.0

    def _call(self, name: str) -> None:
        self.calls.append(name)
        if name in self.fails:
            raise self.fails[name]

    async def feed(self) -> Feed:
        self._call("feed")
        return Feed(self.state, tuple(self.rows.values()))

    async def claim(self, now_ms: int, due_ms: int) -> bool:
        self._call("claim")
        if self.state.stopped_ms is not None or (self.state.tried_ms or 0) >= due_ms:
            return False
        self.state = msgspec.structs.replace(self.state, tried_ms=now_ms)
        return True

    async def write(self, jackpots: Sequence[Jackpot], *, checked_ms: int | None = None, failed: str | None = None,
                    stopped_ms: int | None = None, stopped_why: str | None = None) -> Feed:
        self._call("write")
        await asyncio.sleep(self.write_waits)
        self.rows |= {j.game_id: j for j in jackpots}
        self.state = FeedRow(self.state.tried_ms, checked_ms or self.state.checked_ms,
                             self.state.failures + 1 if failed else 0, failed, stopped_ms, stopped_why)
        self.calls.append("written")
        return Feed(self.state, tuple(self.rows.values()))


@pytest.fixture
def source() -> Iterator[Source]:
    with feeds.source() as it:
        yield it


def job(source: Source | None, store: Memory, now: Callable[[], int] | None = None) -> Job:
    fetcher = None if source is None else Fetcher(source.url, backoff=0.01, deadline=5)
    return Job(store, lambda: RULES, fetcher, *([now] if now else []))


def lines(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


# When a run is due.


@pytest.mark.parametrize("now, last", [
    (ms(2026, 12, 30, 9, 59, 59), ms(2026, 12, 29, 10)), (ms(2026, 12, 30, 10), ms(2026, 12, 30, 10)),
    (ms(2026, 12, 31, 0), ms(2026, 12, 30, 10)), (ms(2027, 1, 1, 9), ms(2026, 12, 31, 10)),
])
def test_the_last_ten_utc(now: int, last: int) -> None:
    assert due(now) == last


@pytest.mark.parametrize("tried, now, asks", [
    (None, NOW, True),
    (ms(2026, 12, 29, 10), NOW, True),
    (ms(2026, 12, 30, 9, 59), NOW, True),          # by hand, just before today's
    (ms(2026, 12, 30, 10), NOW, False),
    (ms(2026, 12, 30, 10), ms(2026, 12, 31, 9, 59), False),
    (ms(2026, 12, 30, 10), ms(2026, 12, 31, 10), True),
    (ms(2026, 12, 31, 10), NOW, False),            # a clock that stepped back
])
def test_a_run_once_a_day_counted_from_the_last_try(source: Source, tried: int | None, now: int, asks: bool) -> None:
    store = Memory(FeedRow(tried_ms=tried))
    asyncio.run(job(source, store, lambda: now).turn())
    assert source.asked == (["powerball", "mega-millions"] if asks else [])
    assert store.state.tried_ms == (now if asks else tried)
    assert ("claim" in store.calls) == asks   # nor does it lock the row


# What a run does with what it's told.


def turn(source: Source, store: Memory) -> Job:
    it = job(source, store)
    asyncio.run(it.turn())
    return it


def test_a_good_run(source: Source) -> None:
    store = Memory(FeedRow(failures=2, last_error="status 500"), [OLD])
    it = turn(source, store)
    assert store.calls == ["feed", "claim", "write", "written"]
    assert {g: (j.jackpot, j.cash) for g, j in store.rows.items()} == feeds.JACKPOTS
    assert store.state.checked_ms is not None and (store.state.failures, store.state.last_error) == (0, None)
    assert it.jackpots() == tuple(store.rows.values())   # without another read


def test_one_game_not_in_yet(source: Source) -> None:
    source.answers(Reply(changes=feeds.NOT_IN), game="powerball")
    store = Memory(FeedRow(checked_ms=5, failures=1, last_error="x"), [OLD])
    turn(source, store)
    assert store.rows["powerball"] == OLD and "mega-millions" in store.rows
    # The source answered, so no failure; but not with every game's.
    assert store.state == FeedRow(tried_ms=store.state.tried_ms, checked_ms=5)


@pytest.mark.parametrize("reply, why", [
    (Reply(403, b""), "status 403"), (Reply(429, b""), "status 429"), (Reply(302, b""), "status 302"),
    (Reply(content=feeds.CHALLENGE), "isn't JSON"), (Reply(content=b"{}"), "breaks its schema"),
])
def test_a_stop_ends_the_run_and_every_later_one(
        source: Source, reply: Reply, why: str, capsys: pytest.CaptureFixture[str]) -> None:
    source.answers(reply, game="powerball")
    store = Memory(FeedRow(checked_ms=5), [OLD])
    it = turn(source, store)
    assert source.asked == ["powerball"]   # Mega Millions isn't asked for
    assert store.state.stopped_ms is not None and why in (store.state.stopped_why or "")
    assert store.state.checked_ms == 5 and store.rows == {"powerball": OLD}
    assert any(x["level"] == "ERROR" and why in str(x.get("why")) for x in lines(capsys))
    # The next day, and after a restart.
    store.state = msgspec.structs.replace(store.state, tried_ms=1)
    asyncio.run(it.turn())
    turn(source, store)
    assert source.asked == ["powerball"] and store.calls.count("claim") == 1


def test_a_stop_keeps_what_was_read_before_it(source: Source) -> None:
    source.answers(Reply(403, b""), game="mega-millions")
    store = Memory()
    turn(source, store)
    assert set(store.rows) == {"powerball"} and store.state.stopped_why == "mega-millions: status 403"
    assert store.state.checked_ms is None


def test_a_failure_is_no_stop_and_the_other_game_is_still_read(source: Source) -> None:
    source.answers(Reply(500, b""), game="powerball")
    store = Memory(FeedRow(checked_ms=5, failures=1), [OLD])
    turn(source, store)
    assert source.asked == ["powerball"] * 3 + ["mega-millions"]
    assert set(store.rows) == {"powerball", "mega-millions"} and store.rows["powerball"] == OLD
    assert store.state == FeedRow(tried_ms=store.state.tried_ms, checked_ms=5, failures=2,
                                  last_error="powerball: status 500")


def test_a_refusal_by_the_database_is_a_stop(source: Source) -> None:
    store = Memory()

    async def run() -> None:
        it = job(source, store)
        write = store.write

        async def refuses(jackpots: Sequence[Jackpot], **found: Any) -> Feed:
            if jackpots:
                raise oracledb.IntegrityError("ORA-02290")
            return await write(jackpots, **found)

        store.write = refuses   # type: ignore[method-assign]
        await it.turn()

    asyncio.run(run())
    assert store.rows == {} and "the database refused the answer" in (store.state.stopped_why or "")


# When the database is away, or another instance is at work.


@pytest.mark.parametrize("error", [Locked(), Unavailable("ORA-02391"), oracledb.OperationalError("DPY-4011")])
def test_a_run_that_cant_be_claimed_asks_nothing(source: Source, error: Exception) -> None:
    store = Memory()
    store.fails["claim"] = error
    turn(source, store)
    assert source.asked == []


@pytest.mark.parametrize("error", [
    Unavailable("ORA-02391"), oracledb.OperationalError("DPY-4011"), ValueError("SECRET")])
def test_with_no_state_read_nothing_is_asked(
        source: Source, error: Exception, capsys: pytest.CaptureFixture[str]) -> None:
    store = Memory()
    store.fails["feed"] = error
    it = turn(source, store)
    assert source.asked == [] and it.jackpots() is None and it.status() is None
    assert "SECRET" not in capsys.readouterr().out


@pytest.mark.parametrize("error", [Locked(), Unavailable("ORA-02391"), oracledb.OperationalError("DPY-4011")])
def test_a_stop_that_cant_be_written_isnt_lost(source: Source, error: Exception) -> None:
    source.answers(Reply(403, b""))
    store = Memory()
    store.fails["write"] = error
    it = turn(source, store)
    assert it.status() == "on 0.0 1"   # the alarm needn't wait for the write
    store.state = FeedRow(tried_ms=1)  # and even with a run due, the next turn writes first
    asyncio.run(it.turn())
    assert source.asked == ["powerball"]
    store.fails.clear()
    asyncio.run(it.turn())
    assert store.state.stopped_why == "powerball: status 403" and source.asked == ["powerball"]


# The switch, and feed-status's line.


def test_switched_off_it_asks_nothing_and_reads_nothing() -> None:
    store = Memory(jackpots=[OLD])

    async def run() -> Job:
        it = job(None, store)
        assert await it.refresh()
        await it.keep()   # which returns
        await it.turn()
        await it.closed()
        return it

    it = asyncio.run(run())
    assert store.calls == [] and it.jackpots() == () and it.status() == "off 0 0"


@pytest.mark.parametrize("state, line", [
    (FeedRow(checked_ms=NOW - 48_240_000), "on 13.4 0"),
    (FeedRow(checked_ms=NOW + HOUR), "on 0.0 0"),
    (FeedRow(checked_ms=NOW - 40 * HOUR, stopped_ms=1, stopped_why="x"), "on 40.0 1"),
    (FeedRow(), "on 3.0 0"),   # no good run yet: since the service started
])
def test_the_status_line(source: Source, state: FeedRow, line: str) -> None:
    times = iter([NOW - 3 * HOUR])
    it = job(source, Memory(state), lambda: next(times, NOW))
    assert it.status() is None
    assert asyncio.run(it.refresh())
    assert it.status() == line


# The loop, and a shutdown.


async def until(true: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not true():
            await asyncio.sleep(0.01)


def keeping(it: Job, then: Callable[["asyncio.Task[None]"], Awaitable[None]]) -> None:
    async def run() -> None:
        task = asyncio.create_task(it.keep())
        await then(task)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await it.closed()

    asyncio.run(run())


def test_it_looks_again_and_a_failed_turn_doesnt_end_it(source: Source, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jobs, "EVERY", 0.02)
    monkeypatch.setattr(jobs, "AGAIN", 0.02)
    store = Memory()
    store.fails["claim"] = RuntimeError()

    async def then(task: "asyncio.Task[None]") -> None:
        await until(lambda: store.calls.count("claim") >= 3)
        store.fails.clear()
        await until(lambda: len(store.rows) == 2)
        n = len(store.calls)
        await until(lambda: len(store.calls) >= n + 3)

    keeping(job(source, store), then)
    assert source.asked == ["powerball", "mega-millions"]


def test_it_wakes_at_ten(source: Source) -> None:
    """A tenth of a second before 10:00 UTC, with today's run still to come."""
    start = ms(2026, 12, 30, 10) - 100
    store = Memory(FeedRow(tried_ms=ms(2026, 12, 29, 10)))

    async def then(task: "asyncio.Task[None]") -> None:
        await until(lambda: len(store.rows) == 2)

    clock: list[float] = []

    def now() -> int:
        t = asyncio.get_running_loop().time()
        clock[:] = clock or [t]
        return start + round((t - clock[0]) * 1000)

    async def run() -> None:
        it = job(source, store, now)
        task = asyncio.create_task(it.keep())
        await then(task)
        task.cancel()

    asyncio.run(run())
    assert store.state.tried_ms is not None and store.state.tried_ms >= ms(2026, 12, 30, 10)


def test_a_shutdown_drops_a_fetch(source: Source) -> None:
    source.answers(Reply(wait=3))
    store = Memory()

    async def then(task: "asyncio.Task[None]") -> None:
        await until(lambda: bool(source.asked))

    keeping(job(source, store), then)
    assert store.calls == ["feed", "claim"] and store.state.tried_ms is not None


def test_a_shutdown_finishes_a_write(source: Source) -> None:
    store = Memory()
    store.write_waits = 0.3

    async def then(task: "asyncio.Task[None]") -> None:
        await until(lambda: "write" in store.calls)
        assert "written" not in store.calls

    keeping(job(source, store), then)
    assert store.calls[-1] == "written" and len(store.rows) == 2
