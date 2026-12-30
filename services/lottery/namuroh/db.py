"""A connection pool as ADR 0010's Python row sets it, on python-oracledb's
asyncio API in thin mode (ADR 0002): minimum 0, one connection opened at a
time, idle sessions closed after a timeout (python-oracledb's default, 0,
keeps them: #193), and a caller waiting a few seconds for a session, then
503. A service with background work holds two pools as the same user, whose
maximums add up to the user's cap.

A refused session (ORA-02391 at the cap; DPY-4011, DPY-6005 or the listener's
refusals when the database is full: #193), or a network that fails, is
retried with backoff for about 3 s, then 503. A wrong password, a locked or
expired account, or no create session isn't (ADR 0002). Giving a connection
back to its pool rolls back what it didn't commit."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import TypedDict, cast

import oracledb

from . import log

RETRIED = {"ORA-02391", "DPY-4011", "DPY-6005", "DPY-6000", "ORA-12516", "ORA-12519", "ORA-12520", "ORA-12523"}
RETRY_FOR = 3.0   # seconds


class Unavailable(Exception):
    """No session in time: the database refused, or the pool stayed full."""


@dataclass(frozen=True)
class Settings:
    dsn: str
    user: str
    password: str = field(repr=False)
    idle_timeout: int   # seconds before an idle session is closed
    wait: int           # seconds a caller waits for a session


class PoolParams(TypedDict):
    user: str
    password: str
    dsn: str
    min: int
    max: int
    increment: int
    timeout: int
    getmode: oracledb.PoolGetMode
    wait_timeout: int


def params(settings: Settings, most: int) -> PoolParams:
    return PoolParams(user=settings.user, password=settings.password, dsn=settings.dsn,
                      min=0, max=most, increment=1, timeout=settings.idle_timeout,
                      getmode=oracledb.POOL_GETMODE_TIMEDWAIT, wait_timeout=settings.wait * 1000)


def create(settings: Settings, most: int) -> oracledb.AsyncConnectionPool:
    """A pool of at most `most` sessions. Opens none until the first caller.
    Called where the event loop runs."""
    return oracledb.create_pool_async(**params(settings, most))


def code(e: Exception) -> str:
    """The error's code, such as ORA-02391 or DPY-6005; its type without one."""
    detail = e.args[0] if e.args else None
    return str(getattr(detail, "full_code", "") or type(e).__name__)


async def acquire(pool: oracledb.AsyncConnectionPool) -> oracledb.AsyncConnection:
    """A connection, to enter with `async with conn:` once it has a name:
    python-oracledb leaves __aenter__ and __await__ unannotated, so `async
    with await pool.acquire() as conn` would leave every call on it
    unchecked."""
    start, wait = time.monotonic(), 0.1
    while True:
        try:
            return cast(oracledb.AsyncConnection, await pool.acquire())
        # The driver gives most network failures a code of its own, but lets a
        # failed name lookup through as Python raises it, an OSError.
        except (oracledb.Error, OSError) as e:
            why = code(e)
            passing = why in RETRIED or isinstance(e, OSError)
            if not passing or time.monotonic() - start > RETRY_FOR:
                log.warn("no database session", error=why)
                raise Unavailable(why) from None
            if wait == 0.1:
                log.info("database session refused; retrying", error=why)
            await asyncio.sleep(wait)
            wait = min(wait * 2, 0.8)
