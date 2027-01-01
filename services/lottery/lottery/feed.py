"""California's answer for one game (ADR 0025, section 5): the request, under
ADR 0021's limits, and every check the answer passes before anything is
written.

Automated use is against the source's terms, so this is stricter than ADR
0021. Any answer but a good one stops the stopgap (Stopped): a refusal, a
redirect, a challenge page, a changed shape, figures that don't fit the
game's rules. Only what says nothing of the source's wishes, a network error,
a timeout or a 5xx, is tried again within the run (Unreachable)."""

from __future__ import annotations

import asyncio
import contextlib
import http.client
import json
import random
import socket
import threading
import zlib
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import jsonschema_rs
import msgspec

from namuroh import log

from .db import Jackpot
from .rules import Rules, Version

# The games asked for, by their numbers there: those whose rules are entered.
GAMES = {"powerball": 12, "mega-millions": 15}
USER_AGENT = "namuroh-lottery/1 (+https://namuroh.com)"   # naming no person
CONNECT = 5.0            # seconds
DEADLINE = 30.0          # seconds for an attempt, start to end
MAX_BYTES = 256 * 1024   # of an answer, decompressed: about 20 times the largest seen
MAX_SAID = 80            # characters kept of a refusal's first line
ATTEMPTS = 3
BACKOFF = 2.0            # seconds before the second attempt, twice that before the third
MIN_JACKPOT = 1_000_000  # dollars, the least the contract takes: less isn't a jackpot in dollars
PACIFIC = ZoneInfo("America/Los_Angeles")
SCHEMA = Path(__file__).with_name("feed.schema.json")


class Stopped(Exception):
    """An answer that stops the stopgap until a person clears it. Says why."""


class Unreachable(Exception):
    """No answer, in every attempt a run makes. Says why the last failed."""


class _Again(Exception):
    """An attempt worth making again."""


# The part of an answer the service reads (feed.schema.json).


class _Read(msgspec.Struct, frozen=True, rename="pascal"):
    pass


class Number(_Read, frozen=True):
    number: str
    is_special: bool


class NextDraw(_Read, frozen=True):
    draw_date: str
    draw_close_date_time: str | None
    jackpot_amount: int | None
    estimated_cash_value: int | None


class LastDraw(_Read, frozen=True):
    draw_date: str
    winning_numbers: dict[str, Number]


class Answer(_Read, frozen=True):
    draw_game_id: int
    next_draw: NextDraw
    most_recent_draw: LastDraw


@dataclass(frozen=True)
class NotIn:
    """The coming draw's jackpot isn't in yet: nothing to write, and no
    failure. Says what the answer had instead."""

    why: str


VALIDATOR = jsonschema_rs.Draft202012Validator(
    json.loads(SCHEMA.read_text(encoding="utf-8")), mask="the value", offline=True)


def read(body: bytes, game_id: str, rules: Rules, now_ms: int) -> Jackpot | NotIn:
    """A game's coming jackpot from its answer. Raises Stopped for one that
    can't be trusted: whatever goes wrong here is the answer's doing."""
    try:
        return _read(body, game_id, rules, now_ms)
    except Stopped:
        raise
    except Exception as e:
        raise Stopped(f"the answer couldn't be read: {type(e).__name__}") from None


def _read(body: bytes, game_id: str, rules: Rules, now_ms: int) -> Jackpot | NotIn:
    try:
        value = msgspec.json.decode(body)
    except (msgspec.DecodeError, UnicodeDecodeError):
        raise Stopped("the answer isn't JSON") from None
    for broken in VALIDATOR.iter_errors(value):
        at = "/".join(str(part) for part in broken.instance_path) or "the answer"
        raise Stopped(f"the answer breaks its schema at {at}: {broken.message}")
    # strict=False only so 165000000.0, as the source writes an amount, is an
    # integer: the schema has already refused every other mismatch.
    answer = msgspec.convert(value, Answer, strict=False)
    if answer.draw_game_id != GAMES[game_id]:
        raise Stopped(f"the answer is for game {answer.draw_game_id}")

    # The last draw's numbers, first: rules that changed with no migration to
    # enter them show here, whether or not the next jackpot is in.
    last = answer.most_recent_draw
    if last.winning_numbers:   # empty until its results are in
        drawn_under = _in_force(rules, game_id, _day(last.draw_date, "the last draw's date"))
        if not _fits(drawn_under, last.winning_numbers.values()):
            raise Stopped("the last draw's numbers don't fit the rules in force")

    coming = answer.next_draw
    # Before its date is read: with no next draw it's 0001-01-01, and every
    # amount is null.
    if not coming.jackpot_amount or not coming.estimated_cash_value:
        return NotIn("no jackpot or cash value")
    draw_date = _day(coming.draw_date, "the next draw's date")
    version = _in_force(rules, game_id, draw_date)
    if version.draw_days[draw_date.weekday()] != "Y":
        raise Stopped("the next draw isn't on one of the game's days")
    if coming.jackpot_amount < MIN_JACKPOT:
        raise Stopped(f"the jackpot is under {MIN_JACKPOT} dollars")
    if coming.estimated_cash_value > coming.jackpot_amount:
        raise Stopped("the cash value is above the jackpot")
    if coming.draw_close_date_time is None:
        raise Stopped("the next draw has a jackpot, and no time its sales close")
    # Pacific time, written with no zone.
    closes = datetime.fromisoformat(coming.draw_close_date_time).replace(tzinfo=PACIFIC)
    closes_ms = int(closes.timestamp()) * 1000
    if closes_ms <= now_ms:
        return NotIn("its draw's sales have closed")
    return Jackpot(game_id=game_id, draw_date=draw_date, version_id=version.version_id,
                   jackpot=coming.jackpot_amount, cash=coming.estimated_cash_value,
                   closes_ms=closes_ms, fetched_ms=now_ms)


def _day(text: str, what: str) -> date:
    """A draw's day, without the time beside it, which means nothing."""
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        raise Stopped(f"{what} isn't a day") from None


def _in_force(rules: Rules, game_id: str, on: date) -> Version:
    version = rules.in_force(game_id, on.isoformat())
    if version is None:
        raise Stopped("a draw is before the first rules entered for the game")
    return version


def _fits(version: Version, numbers: Collection[Number]) -> bool:
    """5 different white numbers and one special number, each in its range."""
    whites = {int(n.number) for n in numbers if not n.is_special}
    special = [int(n.number) for n in numbers if n.is_special]
    return (len(numbers) == 6 and len(whites) == 5 and all(1 <= n <= version.white_max for n in whites)
            and len(special) == 1 and 1 <= special[0] <= version.special_max)


class Fetcher:
    """One request for each game, to the first page of its draws, one draw a
    page: the smallest answer that has the next draw and the last."""

    def __init__(self, base: str, *, backoff: float = BACKOFF, connect: float = CONNECT,
                 deadline: float = DEADLINE) -> None:
        self._base = base.rstrip("/")
        self._backoff = backoff
        self._connect = connect
        self._deadline = deadline

    async def fetch(self, game_id: str) -> bytes:
        """The body of a 200. At most 3 attempts."""
        attempt = 1
        while True:
            try:
                return await self._attempt(f"{self._base}/{GAMES[game_id]}/1/1")
            except (_Again, OSError, http.client.HTTPException) as e:
                why = _why(e, self._deadline)
            if attempt == ATTEMPTS:
                raise Unreachable(why)
            wait = self._backoff * 2 ** (attempt - 1) * random.uniform(0.5, 1.5)
            log.info("fetch failed; retrying", game=game_id, attempt=attempt, why=why, wait_ms=round(wait * 1000))
            await asyncio.sleep(wait)
            attempt += 1

    async def _attempt(self, url: str) -> bytes:
        request = _Request(url, self._connect, self._deadline)
        try:
            async with asyncio.timeout(self._deadline):
                return await _on_a_thread(request.send)
        except TimeoutError:
            if request.refused:   # and its text never came: still a refusal
                raise Stopped(request.refused) from None
            raise
        finally:
            request.abort()   # past the deadline, or on a shutdown, its thread is still waiting


def _why(e: Exception, deadline: float) -> str:
    if isinstance(e, TimeoutError) and not e.args:   # asyncio's own, for the whole attempt
        return f"no whole answer within {deadline:g} s"
    return str(e) if isinstance(e, _Again) else f"{type(e).__name__}: {e}"


class _Request:
    """One GET with Python's own client, which blocks, so a thread runs it. It
    follows no redirect."""

    def __init__(self, url: str, connect: float, deadline: float) -> None:
        parts = urlsplit(url)
        kind = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        self._conn = kind(parts.hostname or "", parts.port, timeout=connect)
        self._path = parts.path
        self._deadline = deadline
        self._sock: socket.socket | None = None
        self._dropped = False
        self.refused = ""   # the refusal, from the moment it's known

    def send(self) -> bytes:
        try:
            self._conn.connect()
            # Kept here too: the client lets go of it once the answer says the
            # connection will close.
            self._sock = self._conn.sock
            if self._dropped:   # while it connected: no one is waiting, so nothing is asked
                raise _Again("dropped")
            self._sock.settimeout(self._deadline)
            self._conn.request("GET", self._path, headers={
                "User-Agent": USER_AGENT, "Accept": "application/json", "Accept-Encoding": "gzip"})
            answer = self._conn.getresponse()
            if answer.status >= 500:
                raise _Again(f"status {answer.status}")
            if answer.status != 200:
                self.refused = f"status {answer.status}"
                raise Stopped(self.refused + _said(answer))
            return _body(answer)
        finally:
            self._conn.close()

    def abort(self) -> None:
        """Ends a request in flight, from another thread. Nothing otherwise."""
        self._dropped = True
        if self._sock is not None:
            with contextlib.suppress(OSError):
                self._sock.shutdown(socket.SHUT_RDWR)


def _said(answer: http.client.HTTPResponse) -> str:
    """A refusal's first line, for its reason, if it's text. The egress proxy's
    own is "egress: not allowed" (services/egress), which isn't the source's."""
    with contextlib.suppress(OSError, http.client.HTTPException, UnicodeDecodeError):
        line = answer.read(MAX_SAID).split(b"\n", 1)[0].decode("ascii").strip()
        if line and line.isprintable():
            return f": {line}"
    return ""


def _body(answer: http.client.HTTPResponse) -> bytes:
    """The body, decompressed, at most MAX_BYTES either way. One cut short is
    a network failure, not an answer: Python's client raises for it only when
    the whole is read at once, so what's left to come is checked here."""
    raw = answer.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise Stopped(f"the answer is over {MAX_BYTES} bytes")
    if answer.length:
        raise _Again("the answer was cut short")
    coding = answer.headers.get("Content-Encoding", "identity").strip().lower()
    if coding == "identity":
        return raw
    if coding != "gzip":
        raise Stopped("the answer is in an encoding that wasn't asked for")
    unzip = zlib.decompressobj(wbits=31)   # gzip's own header and checksum
    try:
        body = unzip.decompress(raw, MAX_BYTES + 1)
    except zlib.error:
        raise Stopped("the answer isn't the gzip it says") from None
    if len(body) > MAX_BYTES:
        raise Stopped(f"the answer is over {MAX_BYTES} bytes")
    if not unzip.eof:
        raise _Again("the answer was cut short")
    return body


async def _on_a_thread[T](work: Callable[[], T]) -> T:
    """The work, on a daemon thread of its own. asyncio's threads would hold
    the process open until a hung one returned, past a shutdown's 10 s."""
    loop = asyncio.get_running_loop()
    done: asyncio.Future[T] = loop.create_future()

    def settle(set_it: Callable[[], None]) -> None:
        def unless_dropped() -> None:
            if not done.done():
                set_it()
        with contextlib.suppress(RuntimeError):   # the loop has closed: no one is waiting
            loop.call_soon_threadsafe(unless_dropped)

    def run() -> None:
        try:
            result = work()
        except Exception as e:
            failed = e
            settle(lambda: done.set_exception(failed))
        else:
            settle(lambda: done.set_result(result))

    threading.Thread(target=run, name="fetch", daemon=True).start()
    return await done
