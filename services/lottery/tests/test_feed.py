"""California's answers (lottery.feed): what each one means, and the request."""

import asyncio
import gzip
import http.client
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from typing import Any

import feeds
import pytest
import rows
from feeds import Reply, Source

from lottery.db import Jackpot
from lottery.feed import MAX_BYTES, Fetcher, NotIn, Stopped, Unreachable, read
from lottery.rules import build

RULES = build(rows.tables())
NOW = int(datetime(2026, 12, 30, 10, tzinfo=UTC).timestamp()) * 1000   # a Wednesday


def ms(*at: int) -> int:
    return int(datetime(*at, tzinfo=UTC).timestamp()) * 1000   # type: ignore[arg-type, misc]


def got(game_id: str = "powerball", now: int = NOW, change: Callable[[dict[str, Any]], object] = lambda _: None,
        **next_draw: Any) -> Jackpot | NotIn:
    value = feeds.answer(game_id, now, **next_draw)
    change(value)
    return read(feeds.body(value), game_id, RULES, now)


# What an answer means.


def test_a_good_answer() -> None:
    assert got() == Jackpot("powerball", date(2027, 1, 2), 2, 234_000_000, 101_000_000, ms(2027, 1, 3, 3), NOW)
    assert got("mega-millions") == Jackpot(
        "mega-millions", date(2027, 1, 1), 4, 87_000_000, 38_500_000, ms(2027, 1, 2, 3, 45), NOW)


def test_its_closing_time_is_pacific_in_summer_too() -> None:
    summer = got(now=ms(2026, 7, 1, 10))
    assert isinstance(summer, Jackpot)
    assert (summer.draw_date, summer.closes_ms) == (date(2026, 7, 4), ms(2026, 7, 5, 2))


def test_the_rules_are_the_ones_in_force_on_the_draws_day() -> None:
    before = got("mega-millions", now=ms(2025, 4, 2, 10))
    assert isinstance(before, Jackpot) and (before.draw_date, before.version_id) == (date(2025, 4, 4), 3)
    after = got("mega-millions", now=ms(2025, 4, 5, 10))
    assert isinstance(after, Jackpot) and (after.draw_date, after.version_id) == (date(2025, 4, 8), 4)


@pytest.mark.parametrize("next_draw, why", [
    (feeds.NOT_IN, "no jackpot"),
    ({"JackpotAmount": 0.0, "EstimatedCashValue": 0.0}, "no jackpot"),
    ({"EstimatedCashValue": None}, "no jackpot"),
    ({"DrawNumber": 0, "DrawDate": "0001-01-01T00:00:00", "DrawCloseDateTime": None, **feeds.NOT_IN}, "no jackpot"),
    ({"DrawDate": "2026-12-28T08:00:00", "DrawCloseDateTime": "2026-12-28T19:00:00"}, "sales have closed"),
])
@pytest.mark.parametrize("game_id", ["powerball", "mega-millions"])
def test_a_jackpot_that_isnt_in_yet_is_no_stop(game_id: str, next_draw: dict[str, Any], why: str) -> None:
    if game_id == "mega-millions" and "closed" in why:
        next_draw = {"DrawDate": "2026-12-29T08:00:00", "DrawCloseDateTime": "2026-12-29T19:45:00"}
    answer = got(game_id, **next_draw)
    assert isinstance(answer, NotIn) and why in answer.why


def numbers(*texts: str) -> Callable[[dict[str, Any]], None]:
    """The last draw's numbers, the special one last, keyed from 1 as some
    games' are."""
    def change(value: dict[str, Any]) -> None:
        value["MostRecentDraw"]["WinningNumbers"] = {
            str(i): {"Number": n, "IsSpecial": i == len(texts)} for i, n in enumerate(texts, 1)}
    return change


@pytest.mark.parametrize("change", [
    numbers("1", "2", "3", "4", "69", "26"), numbers("05", "2", "3", "4", "1", "1"),
    lambda value: value["MostRecentDraw"].update(WinningNumbers={}),   # its results aren't in yet
    lambda value: value.update(New=1),
    lambda value: value["NextDraw"].update(WinningNumbers=None),
])
def test_accepts(change: Callable[[dict[str, Any]], None]) -> None:
    assert isinstance(got(change=change), Jackpot)


@pytest.mark.parametrize("change, why", [
    # Another shape, or another answer in its place.
    (lambda v: (v.clear(), v.update(Message="blocked")), "schema"),
    (lambda v: v.pop("NextDraw"), "schema"),
    (lambda v: v.update(NextDraw=None), "schema at NextDraw"),
    (lambda v: v["NextDraw"].pop("JackpotAmount"), "schema at NextDraw"),
    (lambda v: v["NextDraw"].update(JackpotAmount="234000000"), "schema at NextDraw/JackpotAmount"),
    (lambda v: v["NextDraw"].update(JackpotAmount=234000000.5), "schema at NextDraw/JackpotAmount"),
    (lambda v: v["NextDraw"].update(JackpotAmount=-1), "schema at NextDraw/JackpotAmount"),
    (lambda v: v["NextDraw"].update(JackpotAmount=2e10), "schema at NextDraw/JackpotAmount"),
    (lambda v: v["NextDraw"].update(DrawDate="01/02/2027"), "schema at NextDraw/DrawDate"),
    (lambda v: v["NextDraw"].update(DrawDate="2027-01-02T08:00:00\n"), "schema at NextDraw/DrawDate"),
    (lambda v: v["NextDraw"].update(DrawCloseDateTime="2027-01-02"), "schema at NextDraw/DrawCloseDateTime"),
    (lambda v: v["MostRecentDraw"].update(WinningNumbers=[]), "schema at MostRecentDraw/WinningNumbers"),
    (numbers("1", "2", "3", "4", "x", "6"), "schema at MostRecentDraw/WinningNumbers/5/Number"),
    # The right shape, and figures that don't fit the game.
    (lambda v: v.update(DrawGameId=15), "for game 15"),
    (lambda v: v["NextDraw"].update(DrawDate="2027-01-03T08:00:00"), "one of the game's days"),
    (lambda v: v["NextDraw"].update(DrawDate="2027-02-30T08:00:00"), "isn't a day"),
    (lambda v: v["NextDraw"].update(DrawDate="2015-10-06T08:00:00"), "before the first rules"),
    (lambda v: v["NextDraw"].update(EstimatedCashValue=234_000_001), "above the jackpot"),
    (lambda v: v["NextDraw"].update(JackpotAmount=234, EstimatedCashValue=101), "under 1000000 dollars"),
    (lambda v: v["NextDraw"].update(DrawCloseDateTime=None), "no time its sales close"),
    (lambda v: v["NextDraw"].update(DrawCloseDateTime="2027-02-30T19:00:00"), "couldn't be read: ValueError"),
    # New rules that no migration has entered.
    (numbers("1", "2", "3", "4", "70", "26"), "don't fit the rules"),
    (numbers("1", "2", "3", "4", "5", "27"), "don't fit the rules"),
    (numbers("0", "2", "3", "4", "5", "6"), "don't fit the rules"),
    (numbers("1", "2", "3", "4", "4", "6"), "don't fit the rules"),
    (numbers("1", "2", "3", "4", "6"), "don't fit the rules"),
    (numbers("1", "2", "3", "4", "5", "6", "7"), "don't fit the rules"),
])
def test_stops_at(change: Callable[[dict[str, Any]], object], why: str) -> None:
    with pytest.raises(Stopped) as e:
        got(change=change)
    assert why in str(e.value)


def test_new_rules_stop_it_even_with_no_jackpot_in() -> None:
    with pytest.raises(Stopped, match="don't fit the rules"):
        got(change=numbers("1", "2", "3", "4", "70", "26"), **feeds.NOT_IN)


@pytest.mark.parametrize("raw", [feeds.CHALLENGE, b"", b"null", b"[]", b'{"DrawGameId": 12', b"\xff", b"NaN"])
def test_stops_at_anything_in_the_jsons_place(raw: bytes) -> None:
    with pytest.raises(Stopped):
        read(raw, "powerball", RULES, NOW)


def test_a_reason_never_repeats_the_answer() -> None:
    with pytest.raises(Stopped) as e:
        got(JackpotAmount="SECRET")
    assert "SECRET" not in str(e.value)


# The request.


@pytest.fixture
def source() -> Iterator[Source]:
    with feeds.source() as it:
        yield it


def fetch(source: Source, game_id: str = "powerball", deadline: float = 5) -> bytes:
    return asyncio.run(Fetcher(source.url, backoff=0.01, deadline=deadline).fetch(game_id))


def test_asks_for_the_smallest_page_and_says_who_it_is(source: Source) -> None:
    assert b"DrawGameId" in fetch(source)
    assert b"DrawGameId" in fetch(source, "mega-millions")
    assert source.asked == ["powerball", "mega-millions"]
    assert source.headers[0]["User-Agent"] == "namuroh-lottery/1 (+https://namuroh.com)"
    assert source.headers[0]["Accept-Encoding"] == "gzip"


def test_reads_gzip(source: Source) -> None:
    source.answers(Reply(content=gzip.compress(b"{}"), headers={"Content-Encoding": "gzip"}))
    assert fetch(source) == b"{}"


@pytest.mark.parametrize("status", [201, 204, 301, 302, 304, 400, 401, 403, 404, 418, 429])
def test_any_refusal_stops_it_at_the_first_request(source: Source, status: int) -> None:
    source.answers(Reply(status, b"", {"Location": "/feed/12/1/1", "Retry-After": "0"}))
    with pytest.raises(Stopped, match=f"status {status}"):
        fetch(source)
    assert source.asked == ["powerball"]


@pytest.mark.parametrize("reply, why", [
    # The egress proxy's own (services/egress/Caddyfile).
    (Reply(403, b"egress: not allowed"), "status 403: egress: not allowed"),
    (Reply(429, b"slow down\r\nplease"), "status 429: slow down"),
    (Reply(403, b"<p>" + b"x" * 200), "status 403: <p>" + "x" * 77),
    (Reply(403, b"cut", missing=10), "status 403: cut"),
    # Nothing to read, or nothing that's text.
    (Reply(403, b"\nno first line"), "status 403"),
    (Reply(403, gzip.compress(b"x"), {"Content-Encoding": "gzip"}), "status 403"),
    (Reply(403, b"\x1b[2Jtext"), "status 403"),
    (Reply(403, "refusé".encode()), "status 403"),
    # Its text never comes: the refusal has, so it isn't asked again.
    (Reply(403, b"late", stall=1), "status 403"),
])
def test_a_refusal_keeps_its_first_line(source: Source, reply: Reply, why: str) -> None:
    source.answers(reply)
    with pytest.raises(Stopped) as e:
        fetch(source, deadline=0.3)
    assert str(e.value) == why and source.asked == ["powerball"]


@pytest.mark.parametrize("reply, why", [
    (Reply(500, b""), "status 500"), (Reply(503, b""), "status 503"),
    (Reply(content=b"{}", missing=10), "cut short"),
    (Reply(content=gzip.compress(b"{}" * 99)[:-9], headers={"Content-Encoding": "gzip"}), "cut short"),
    (Reply(wait=1), "no whole answer within 0.3 s"),
])
def test_a_failure_is_tried_three_times(source: Source, reply: Reply, why: str) -> None:
    source.answers(reply)
    with pytest.raises(Unreachable, match=why):
        fetch(source, deadline=0.3)
    assert len(source.asked) == 3


def test_a_failure_then_an_answer(source: Source) -> None:
    source.answers(Reply(500, b""), Reply(500, b""), Reply(content=b"{}"))
    assert fetch(source) == b"{}"
    source.answers(Reply(500, b""), Reply(403, b""))
    with pytest.raises(Stopped, match="status 403"):
        fetch(source)
    assert len(source.asked) == 5


def test_no_server_is_a_failure() -> None:
    with pytest.raises(Unreachable, match="Connection"):
        asyncio.run(Fetcher("http://127.0.0.1:1/feed", backoff=0.01).fetch("powerball"))


@pytest.mark.parametrize("content, encoding, why", [
    (b" " * (MAX_BYTES + 1), "identity", "over 262144 bytes"),
    (gzip.compress(b" " * (MAX_BYTES + 1)), "gzip", "over 262144 bytes"),
    (b"{}", "br", "an encoding that wasn't asked for"),
    (b"{}", "gzip", "isn't the gzip it says"),
])
def test_stops_at_a_body_it_cant_take(source: Source, content: bytes, encoding: str, why: str) -> None:
    source.answers(Reply(content=content, headers={"Content-Encoding": encoding}))
    with pytest.raises(Stopped, match=why):
        fetch(source)
    assert len(source.asked) == 1


def test_a_cap_sized_body_is_taken(source: Source) -> None:
    source.answers(Reply(content=b" " * MAX_BYTES))
    assert len(fetch(source)) == MAX_BYTES


def test_a_fetch_is_dropped_at_once(source: Source) -> None:
    source.answers(Reply(wait=3))

    async def run() -> float:
        task = asyncio.create_task(Fetcher(source.url).fetch("powerball"))
        while not source.asked:
            await asyncio.sleep(0.01)
        start = time.monotonic()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return time.monotonic() - start

    assert asyncio.run(run()) < 0.5
    assert len(source.asked) == 1
    # Its connection is closed, so its thread ends too, well before an answer.
    until = time.monotonic() + 1
    while any(t.name == "fetch" for t in threading.enumerate()):
        assert time.monotonic() < until
        time.sleep(0.01)


def test_a_connection_made_too_late_asks_nothing(source: Source, monkeypatch: pytest.MonkeyPatch) -> None:
    connect = http.client.HTTPConnection.connect

    def slowly(conn: http.client.HTTPConnection) -> None:
        time.sleep(0.3)
        connect(conn)

    monkeypatch.setattr(http.client.HTTPConnection, "connect", slowly)
    with pytest.raises(Unreachable, match="no whole answer"):
        fetch(source, deadline=0.1)
    time.sleep(0.5)
    assert source.asked == []


def test_a_backoff_doubles_and_varies(source: Source, monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    sleep = asyncio.sleep

    async def short(seconds: float) -> None:
        waits.append(seconds)
        await sleep(0)

    monkeypatch.setattr(asyncio, "sleep", short)
    source.answers(Reply(500, b""))
    for _ in range(20):
        with pytest.raises(Unreachable):
            asyncio.run(Fetcher(source.url).fetch("powerball"))
    first, second = waits[::2], waits[1::2]
    assert len(first) == len(second) == 20
    assert all(1 <= w <= 3 for w in first) and all(2 <= w <= 6 for w in second)
    assert len(set(waits)) > 30
