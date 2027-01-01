"""The stopgap's daily job (ADR 0025, section 5), inside the service, and what
it last read of its tables, in memory: the jackpots GET /current answers
from, and feed-status's line. So no request, and no check, takes a session.

- **Once a day,** at 10:00 UTC, 2 or 3 am Pacific, after the evening's draws.
  A run is due when the last 10:00 UTC is later than the last try, and the
  try is stored before the first request: no restart, deploy, crash or second
  instance asks again that day, whatever became of it.
- **It stops** at the first refusal, block or answer that fails a check
  (feed.Stopped), across restarts, until a person runs feed-clear.
- **A jackpot that isn't in yet** isn't a failure: nothing is written for it,
  the last good row stays, and checked_ms doesn't move, so the stale alarm
  covers it if it lasts.
- **At a shutdown** a fetch in flight is dropped, and a write that has
  started finishes (ADR 0021)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

import oracledb

from namuroh import log
from namuroh.db import Unavailable, code

from .clock import now_ms
from .db import Feed, Jackpot, Locked
from .feed import GAMES, Fetcher, NotIn, Stopped, Unreachable, read
from .rules import Rules

HOUR = 3_600_000           # milliseconds
DAY = 24 * HOUR
AT = 10 * HOUR             # each run's time, from midnight UTC
EVERY = 600.0              # seconds between looks at the tables, as the rules' refresh
AGAIN = 10.0               # while nothing has been read of them


def due(now: int) -> int:
    """The last 10:00 UTC."""
    return (now - AT) // DAY * DAY + AT


class Store(Protocol):
    """What the job reads and writes: db.Database, or a stand-in in tests."""

    async def feed(self) -> Feed: ...

    async def claim(self, now_ms: int, due_ms: int) -> bool: ...

    async def write(self, jackpots: Sequence[Jackpot], *, checked_ms: int | None = None, failed: str | None = None,
                    stopped_ms: int | None = None, stopped_why: str | None = None) -> Feed: ...


@dataclass(frozen=True)
class Run:
    """What a run found, to be written."""

    jackpots: tuple[Jackpot, ...]
    checked_ms: int | None = None    # set when every game's jackpot was read
    failed: str | None = None
    stopped_ms: int | None = None
    stopped_why: str | None = None


class Job:
    """With no fetcher the switch is off: nothing runs, and there's no jackpot."""

    def __init__(self, store: Store, rules: Callable[[], Rules], fetcher: Fetcher | None,
                 now: Callable[[], int] = now_ms) -> None:
        self._store = store
        self._rules = rules
        self._fetcher = fetcher
        self._now = now
        self._started_ms = now()
        self._feed: Feed | None = None
        self._found: Run | None = None                     # not written yet
        self._writing: asyncio.Task[bool] | None = None

    def jackpots(self) -> tuple[Jackpot, ...] | None:
        """Each game's current one; None while the table hasn't been read."""
        if self._fetcher is None:
            return ()
        return None if self._feed is None else self._feed.jackpots

    def status(self) -> str | None:
        """feed-status's line, FEED AGE_HOURS STOPPED: `on 13.4 0`, or `off 0
        0`, which no alarm fires on. None while the state hasn't been read.
        Before the first good run the age counts from the service's start, so
        a job that never succeeds still ages into the alarm."""
        if self._fetcher is None:
            return "off 0 0"
        if self._feed is None:
            return None
        state = self._feed.state
        since = self._started_ms if state.checked_ms is None else state.checked_ms
        found = self._found is not None and self._found.stopped_ms is not None
        stopped = found or state.stopped_ms is not None
        return f"on {max(self._now() - since, 0) / HOUR:.1f} {int(stopped)}"

    async def refresh(self) -> bool:
        """One read of the two tables. A failure is logged, and changes nothing."""
        if self._fetcher is None:
            return True
        try:
            new = await self._store.feed()
        except Unavailable:
            return False   # logged where it was refused
        except oracledb.Error as e:
            log.warn("the feed's state not read", error=code(e))
            return False
        except Exception as e:
            log.error("the feed's state not read", **log.failure(e))
            return False
        if new.state.stopped_ms is not None and self._feed is None:
            log.warn("the feed is stopped until feed-clear", why=new.state.stopped_why)
        self._feed = new
        return True

    async def keep(self) -> None:
        """The job, for as long as the service runs."""
        while self._fetcher is not None:
            try:
                await self.turn()
            except Exception as e:
                log.error("the feed's job failed", **log.failure(e))
            now = self._now()
            wait = EVERY if self._feed is not None else AGAIN
            await asyncio.sleep(min(wait, (due(now) + DAY - now) / 1000))

    async def turn(self) -> None:
        """Looks at the state, and runs if a run is due. What an earlier run
        found comes first, if it isn't written yet: a stop that was lost would
        let the next run ask again."""
        if self._found is not None and not await self._write():
            return
        if self._fetcher is None or not await self.refresh() or self._feed is None:
            return
        state, now = self._feed.state, self._now()
        if state.stopped_ms is not None or (state.tried_ms is not None and state.tried_ms >= due(now)):
            return
        if await self._claim(now):
            self._found = await self._run(self._fetcher)
            await self._write()

    async def closed(self) -> None:
        """Once keep() is canceled: waits for a write that has started."""
        if self._writing is not None:
            await asyncio.wait({self._writing})

    async def _claim(self, now: int) -> bool:
        try:
            if await self._store.claim(now, due(now)):
                return True
        except Locked:
            pass
        except (Unavailable, oracledb.Error) as e:
            log.warn("the feed's run not started", error=code(e))
            return False
        log.info("another instance has the feed's run; skipped")
        return False

    async def _run(self, fetcher: Fetcher) -> Run:
        """One request for each game, one after another."""
        found: list[Jackpot] = []
        failed = None
        for game_id in GAMES:
            try:
                got = read(await fetcher.fetch(game_id), game_id, self._rules(), self._now())
            except Stopped as e:
                why = f"{game_id}: {e}"
                log.error("the feed is stopped until feed-clear", why=why)
                return Run(tuple(found), failed=failed, stopped_ms=self._now(), stopped_why=why)
            except Unreachable as e:
                failed = f"{game_id}: {e}"
                log.warn("fetch failed; keeping the last good jackpot", why=failed)
                continue
            if isinstance(got, NotIn):
                log.info("the next jackpot isn't in yet", game=game_id, why=got.why)
                continue
            found.append(got)
        whole = len(found) == len(GAMES)
        return Run(tuple(found), checked_ms=self._now() if whole else None, failed=failed)

    async def _write(self) -> bool:
        """Writes what a run found, and finishes even if this is canceled."""
        self._writing = asyncio.create_task(self._write_found())
        return await asyncio.shield(self._writing)

    async def _write_found(self) -> bool:
        """Whether it's written. If not, the next turn tries again."""
        found = self._found
        if found is None:
            return True
        try:
            self._feed = await self._store.write(
                found.jackpots, checked_ms=found.checked_ms, failed=found.failed, stopped_ms=found.stopped_ms,
                stopped_why=found.stopped_why)
        except (oracledb.IntegrityError, oracledb.DataError) as e:
            # The tables' own checks refused what the reader's let through:
            # an answer that can't be trusted, so a stop like any other.
            why = f"the database refused the answer: {code(e)}"
            log.error("the feed is stopped until feed-clear", why=why)
            self._found = Run((), stopped_ms=self._now(), stopped_why=why)
            return await self._write_found()
        except Locked:
            log.warn("what the feed's run found isn't written: its row is locked")
            return False
        except (Unavailable, oracledb.Error) as e:
            log.warn("what the feed's run found isn't written", error=code(e))
            return False
        self._found = None
        log.info("wrote the feed", jackpots=len(found.jackpots), whole=found.checked_ms is not None)
        return True
