"""The stopgap's job against a real database, with the tables, the checks and
the grants the migrations give it: the service's own process where a restart
or a command is the point, and its job in this one where the clock is."""

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import feeds
import oracledb
import pytest
from feeds import Reply, Source
from oracle import CONFIG, SETTINGS, sessions
from test_main import ask, end, listening

from lottery.clock import now_ms
from lottery.db import Database, FeedRow, Locked
from lottery.feed import Fetcher
from lottery.job import DAY, Job
from lottery.rules import Cache, Rules, build
from namuroh import db

BOTH = ["powerball", "mega-millions"]


@pytest.fixture
def source() -> Iterator[Source]:
    with feeds.source() as it:
        yield it


def change(admin: oracledb.Connection, sql: str, **binds: object) -> None:
    with admin.cursor() as cur:
        cur.execute(sql, binds)
    admin.commit()


@pytest.fixture(autouse=True)
def fresh(admin: oracledb.Connection) -> Iterator[None]:
    """The tables as the migrations leave them, before and after each test."""
    def reset() -> None:
        change(admin, "delete from svc_lottery.jackpots")
        change(admin, """update svc_lottery.feed_state set tried_ms = null, checked_ms = null, failures = 0,
                         last_error = null, stopped_ms = null, stopped_why = null""")
    reset()
    yield
    reset()


def state(admin: oracledb.Connection) -> FeedRow:
    with admin.cursor() as cur:
        cur.execute(f"select {', '.join(FeedRow.__struct_fields__)} from svc_lottery.feed_state")
        [row] = cur.fetchall()
        return FeedRow(*row)


def stored(admin: oracledb.Connection) -> list[tuple[str, str, int, int]]:
    with admin.cursor() as cur:
        cur.execute("""select game_id, to_char(draw_date, 'YYYY-MM-DD'), jackpot_cents / 100, cash_cents / 100
                       from svc_lottery.jackpots order by game_id, draw_date""")
        return [(g, d, int(j), int(c)) for g, d, j, c in cur.fetchall()]


def versions(admin: oracledb.Connection) -> tuple[int, int]:
    """How many stored jackpots there are, and how many have the latest
    version whose first draw is on or before theirs, which no check
    constraint can hold (ADR 0025, section 2)."""
    with admin.cursor() as cur:
        cur.execute("""select count(*), count(case when j.version_id = (
                         select max(v.version_id) keep (dense_rank last order by v.first_draw)
                         from svc_lottery.rule_versions v where v.game_id = j.game_id and v.first_draw <= j.draw_date)
                       then 1 end) from svc_lottery.jackpots j""")
        [(rows, latest)] = cur.fetchall()
        return int(rows), int(latest)


def another_day(admin: oracledb.Connection) -> None:
    """The last try, a day earlier: so a run is due."""
    change(admin, "update svc_lottery.feed_state set tried_ms = tried_ms - :day", day=DAY)


# The process.


class Service:
    """The service, as its container runs it, asking the stub source."""

    def __init__(self, source: Source, switch: str = "on") -> None:
        self.env = {**os.environ, "FEED": switch, "FEED_URL": source.url}
        self.process = subprocess.Popen([sys.executable, "-P", "-m", "lottery"], env=self.env,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.until(lambda: listening(8081), 30)

    def until(self, true: Callable[[], bool], within: float = 10) -> None:
        end_at = time.monotonic() + within
        while not true():
            assert time.monotonic() < end_at and self.process.poll() is None
            time.sleep(0.05)

    def get(self, path: str) -> Any:
        got = ask(8080, f"GET {path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode())
        head, _, body = got.partition(b"\r\n\r\n")
        assert head.startswith(b"HTTP/1.1 200 "), head
        return json.loads(body)

    def current(self) -> list[dict[str, Any]]:
        games: list[dict[str, Any]] = self.get("/current")["games"]
        return games

    def command(self, name: str) -> str:
        done = subprocess.run([sys.executable, "-P", "-m", "lottery", name], env=self.env,
                              capture_output=True, text=True)
        assert (done.returncode, done.stderr) == (0, ""), done
        return done.stdout

    def stop(self) -> list[dict[str, object]]:
        """SIGTERM. The lines it logged."""
        self.process.send_signal(signal.SIGTERM)
        code, lines = end(self.process)
        assert code == 0 and lines[-1]["msg"] == "stopped"
        return lines


def test_a_run_then_a_restart(source: Source, admin: oracledb.Connection) -> None:
    before = now_ms()
    service = Service(source)
    try:
        service.until(lambda: len(service.current()) == 2)
        games = service.current()
        assert [g["name"] for g in games] == ["Mega Millions", "Powerball"]
        for g in games:
            assert (g["jackpot"], g["cash"]) == feeds.JACKPOTS[g["game"]]
            value = service.get(f"/games/{g['game']}/value?on={g['draw_date']}&jackpot={g['jackpot']}&cash={g['cash']}")
            assert (g["total"], g["small"], g["jackpot_part"], g["tickets"]) == (
                value["total"], value["set_prizes"], value["tiers"][0]["returns"], value["tickets"])
        assert service.command("feed-status") == "on 0.0 0\n"
        assert service.command("feed-clear") == "not stopped: nothing to clear\n"
    finally:
        service.stop()
    after = state(admin)
    assert after.tried_ms is not None and before <= after.tried_ms <= (after.checked_ms or 0)
    assert (after.failures, after.stopped_ms) == (0, None)
    assert stored(admin) == [(g["game"], g["draw_date"], g["jackpot"], g["cash"]) for g in games]
    assert source.asked == BOTH

    # A restart asks nothing that day, and its first answer has the jackpots.
    service = Service(source)
    try:
        assert service.current() == games
        time.sleep(1)
    finally:
        service.stop()
    assert source.asked == BOTH
    # A day later, it asks again.
    another_day(admin)
    service = Service(source)
    try:
        service.until(lambda: source.asked == BOTH * 2)
    finally:
        service.stop()


def test_a_crash_doesnt_ask_twice_in_a_day(source: Source, admin: oracledb.Connection) -> None:
    source.answers(Reply(wait=20))
    service = Service(source)
    service.until(lambda: source.asked == ["powerball"])
    service.process.kill()   # SIGKILL, with a request in flight
    service.process.communicate()
    source.answers(Reply())
    tried = state(admin).tried_ms
    assert tried is not None
    service = Service(source)
    try:
        time.sleep(1.5)
        assert service.current() == []
    finally:
        service.stop()
    assert source.asked == ["powerball"] and state(admin) == FeedRow(tried_ms=tried)


def test_a_stop_outlives_a_restart_and_only_feed_clear_ends_it(source: Source, admin: oracledb.Connection) -> None:
    service = Service(source)
    try:
        service.until(lambda: len(service.current()) == 2)
        good = service.current()
    finally:
        service.stop()
    another_day(admin)
    source.answers(Reply(403, b""))
    service = Service(source)
    try:
        service.until(lambda: state(admin).stopped_ms is not None)
        assert source.asked == [*BOTH, "powerball"]
        service.until(lambda: service.command("feed-status") == "on 0.0 1\n")
        assert service.current() == good   # the last good ones, with their own as_of
    finally:
        lines = service.stop()
    assert any(x["level"] == "ERROR" and x.get("why") == "powerball: status 403" for x in lines)

    source.answers(Reply())   # and the source would answer again
    for _ in range(2):
        another_day(admin)
        service = Service(source)
        try:
            time.sleep(1.5)
            assert service.command("feed-status") == "on 0.0 1\n" and service.current() == good
        finally:
            service.stop()
    assert source.asked == [*BOTH, "powerball"]
    assert state(admin).stopped_why == "powerball: status 403"

    service = Service(source)
    try:
        said = service.command("feed-clear")
        assert said.startswith("cleared the stop of 20") and "powerball: status 403" in said
        assert "within 10 minutes" in said
        assert state(admin).stopped_ms is None
    finally:
        service.stop()
    service = Service(source)
    try:
        service.until(lambda: source.asked == [*BOTH, "powerball", *BOTH])
        service.until(lambda: service.command("feed-status") == "on 0.0 0\n")
    finally:
        service.stop()


def test_switched_off_nothing_is_asked_and_no_game_is_current(source: Source, admin: oracledb.Connection) -> None:
    service = Service(source)
    try:
        service.until(lambda: len(service.current()) == 2)
    finally:
        service.stop()
    another_day(admin)
    asked = list(source.asked)
    service = Service(source, "off")
    try:
        time.sleep(1.5)
        assert service.get("/current") == {"source": "California Lottery", "games": []}
        assert service.command("feed-status") == "off 0 0\n"
    finally:
        service.stop()
    assert source.asked == asked


# The job, on tables of its own rules.


class Instance:
    """An instance of the service's job, with pools of its own."""

    def __init__(self, source: Source, rules: Rules, now: Callable[[], int] = now_ms) -> None:
        self.database = Database(CONFIG)
        self.job = Job(self.database, lambda: rules, Fetcher(source.url, backoff=0.01, deadline=5), now)


def run(source: Source, *, at: int | None = None, instances: int = 1) -> None:
    """A turn of each instance's job, at once, now or at a time given."""
    async def turns() -> None:
        rules_of = Database(CONFIG)
        try:
            rules = build(await rules_of.read())
        finally:
            await rules_of.close()
        them = [Instance(source, rules, now_ms if at is None else lambda: at) for _ in range(instances)]
        try:
            await asyncio.gather(*(i.job.turn() for i in them))
        finally:
            for i in them:
                await i.database.close()

    asyncio.run(turns())


def test_two_instances_never_both_ask(source: Source, admin: oracledb.Connection) -> None:
    source.answers(Reply(wait=0.05))
    for n in range(1, 16):
        run(source, instances=2)
        assert source.asked == BOTH * n
        another_day(admin)
    assert source.most == 1 and len(stored(admin)) == 2


def test_a_jackpot_not_in_yet_is_neither_written_nor_a_stop(source: Source, admin: oracledb.Connection) -> None:
    run(source)
    good, was = stored(admin), state(admin)
    another_day(admin)
    source.answers(Reply(changes=feeds.NOT_IN))
    run(source)
    assert source.asked == BOTH * 2 and stored(admin) == good
    after = state(admin)
    assert (after.checked_ms, after.failures, after.last_error, after.stopped_ms) == (was.checked_ms, 0, None, None)
    # And the next day's run goes ahead.
    another_day(admin)
    run(source)
    assert source.asked == BOTH * 3


def test_a_draws_jackpot_is_corrected_and_the_next_draws_added(source: Source, admin: oracledb.Connection) -> None:
    run(source)
    [_, (game, day, _, _)] = stored(admin)
    another_day(admin)
    raised = {"JackpotAmount": 250_000_000.0, "EstimatedCashValue": 110_000_000.0}
    source.answers(Reply(changes=raised), game="powerball")
    run(source)
    assert (game, day, 250_000_000, 110_000_000) in stored(admin) and len(stored(admin)) == 2
    # The next draw, a week on, is the current one; the first stays.
    later = (datetime.fromisoformat(day) + timedelta(7)).date()
    another_day(admin)
    following = {"DrawDate": f"{later}T08:00:00", "DrawCloseDateTime": f"{later}T19:00:00"}
    source.answers(Reply(changes=following), game="powerball")
    run(source)

    async def current() -> dict[str, str]:
        database = Database(CONFIG)
        try:
            return {j.game_id: str(j.draw_date) for j in (await database.feed()).jackpots}
        finally:
            await database.close()

    assert len(stored(admin)) == 3 and versions(admin) == (3, 3)
    assert asyncio.run(current())["powerball"] == str(later)


def test_a_draw_has_the_version_in_force_on_its_day(source: Source, admin: oracledb.Connection) -> None:
    """The last draw under Mega Millions' 2017 rules, then the first under
    2025's, each read the day before."""
    for day in ("2025-04-03", "2025-04-07"):
        at = int(datetime.fromisoformat(f"{day}T10:00:00+00:00").timestamp()) * 1000
        for game in BOTH:
            source.answers(Reply(content=feeds.body(feeds.answer(game, at))), game=game)
        run(source, at=at)
    assert [d for g, d, _, _ in stored(admin) if g == "mega-millions"] == ["2025-04-04", "2025-04-08"]
    assert versions(admin) == (4, 4)
    with admin.cursor() as cur:
        cur.execute("select count(distinct version_id) from svc_lottery.jackpots where game_id = 'mega-millions'")
        assert cur.fetchone() == (2,)


def test_a_failure_is_counted_and_a_good_run_clears_it(source: Source, admin: oracledb.Connection) -> None:
    source.answers(Reply(500, b""))
    run(source)
    another_day(admin)
    run(source)
    after = state(admin)
    assert (after.failures, after.last_error, after.checked_ms, after.stopped_ms) == (
        2, "mega-millions: status 500", None, None)
    another_day(admin)
    source.answers(Reply())
    run(source)
    after = state(admin)
    assert (after.failures, after.last_error) == (0, None) and after.checked_ms is not None


def test_what_the_tables_refuse_is_a_stop(source: Source, admin: oracledb.Connection) -> None:
    """An answer the reader takes, by rules that differ from the tables': the
    draw days' check (svc_lottery/043) refuses it."""
    async def turn() -> None:
        database = Database(CONFIG)
        cache = Cache(database.read)
        assert await cache.refresh()
        rules = cache.rules
        for v in rules.versions:
            object.__setattr__(v, "draw_days", "YYYYYYY")
        sunday = datetime.now(UTC).date() + timedelta(1)
        while sunday.weekday() != 6:
            sunday += timedelta(1)
        source.answers(Reply(changes={"DrawDate": f"{sunday}T08:00:00", "DrawCloseDateTime": f"{sunday}T19:00:00"}))
        try:
            await Job(database, lambda: rules, Fetcher(source.url)).turn()
        finally:
            await database.close()

    asyncio.run(turn())
    assert stored(admin) == []
    assert state(admin).stopped_why == "the database refused the answer: ORA-02290"


def test_a_locked_row_keeps_what_was_found(source: Source, admin: oracledb.Connection) -> None:
    async def turns() -> None:
        database = Database(CONFIG)
        cache = Cache(database.read)
        assert await cache.refresh()
        job = Job(database, lambda: cache.rules, Fetcher(source.url))
        try:
            with admin.cursor() as cur:
                source.answers(Reply(403, b"", wait=0.5))
                turn = asyncio.create_task(job.turn())
                while not source.asked:
                    await asyncio.sleep(0.01)
                cur.execute("select 1 from svc_lottery.feed_state for update")   # feed-clear, say
                await turn
                assert job.status() == "on 0.0 1"
                with pytest.raises(Locked):
                    await database.clear()
                admin.rollback()
                assert state(admin).stopped_ms is None
            await job.turn()
        finally:
            await database.close()

    asyncio.run(turns())
    assert state(admin).stopped_why == "powerball: status 403" and source.asked == ["powerball"]


def test_another_instances_stop_holds(admin: oracledb.Connection) -> None:
    """One stored after this instance last looked: it claims no run, and a
    good run it couldn't write until now doesn't clear it."""
    change(admin, "update svc_lottery.feed_state set stopped_ms = 5, stopped_why = 'a refusal'")

    async def late() -> bool:
        database = Database(CONFIG)
        try:
            claimed = await database.claim(now_ms(), now_ms())
            await database.write((), checked_ms=6)
            return claimed
        finally:
            await database.close()

    assert not asyncio.run(late())
    assert state(admin) == FeedRow(checked_ms=6, stopped_ms=5, stopped_why="a refusal")


def test_a_long_reason_is_cut_to_fit(source: Source, admin: oracledb.Connection) -> None:
    async def write() -> None:
        database = Database(CONFIG)
        try:
            await database.write((), failed="\u00e9" * 999, stopped_ms=1, stopped_why="\u00e9" * 999)
        finally:
            await database.close()

    asyncio.run(write())
    after = state(admin)
    assert (after.last_error, after.stopped_why) == ("\u00e9" * 400, "\u00e9" * 400)


# The pools (ADR 0010): both at work at once, as the one runtime user.


def test_the_two_pools_hold_three_sessions_under_load(source: Source, admin: oracledb.Connection) -> None:
    """8 readers on the request pool, the job on its own every 2 seconds, and
    the rules' refresh beside it, for 30 seconds: at most the profile's 3
    sessions, all of them used, and nothing refused."""
    lasts = 30.0

    async def load() -> tuple[int, int, int, list[float], str | None]:
        database = Database(CONFIG)
        cache = Cache(database.read)
        assert await cache.refresh()
        clock = now_ms()
        job = Job(database, lambda: cache.rules, Fetcher(source.url, backoff=0.01), lambda: clock)
        until = time.monotonic() + lasts
        waited: list[float] = []

        async def reads() -> int:
            n = 0
            while time.monotonic() < until:
                start = time.monotonic()
                conn = await db.acquire(database.requests)
                async with conn:
                    assert await conn.fetchall("select * from svc_lottery.tiers")
                waited.append(time.monotonic() - start)
                n += 1
            return n

        async def works() -> int:
            nonlocal clock
            n = 0
            while time.monotonic() < until:
                clock = max(now_ms(), clock)
                await asyncio.to_thread(another_day, other)
                await job.turn()
                n += 1
                await asyncio.sleep(2)
            return n

        async def refreshes() -> int:
            n = 0
            while time.monotonic() < until:
                assert await cache.refresh()
                n += 1
                await asyncio.sleep(0.5)
            return n

        async def peaks() -> int:
            peak = 0
            while time.monotonic() < until:
                peak = max(peak, await asyncio.to_thread(sessions, admin))
                await asyncio.sleep(0.2)
            return peak

        try:
            got = await asyncio.gather(peaks(), works(), refreshes(), *(reads() for _ in range(8)))
        finally:
            await database.close()
        return got[0], got[1], sum(got[3:]), sorted(waited), job.status()

    # Its own connection: `admin` counts sessions meanwhile.
    with oracledb.connect(user=os.environ["ADMIN_USER"], password=os.environ["ADMIN_PASSWORD"],
                          dsn=SETTINGS.dsn) as other:
        peak, runs, read, waited, status = asyncio.run(load())
    p50, p95 = (waited[int(len(waited) * p)] * 1000 for p in (0.5, 0.95))
    print(f"MEASURED: peak {peak} sessions over {lasts:.0f} s; {read} reads, p50 {p50:.1f} ms, p95 {p95:.1f} ms; "
          f"{runs} runs")
    assert peak == 3
    assert runs >= 10 and source.asked == BOTH * runs and status == "on 0.0 0"
