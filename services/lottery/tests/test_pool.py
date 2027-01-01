"""The pools' settings (ADR 0010) and the retry of a refused session
(namuroh.db), with no database."""

import asyncio
import json
import socket
from types import SimpleNamespace
from typing import cast

import oracledb
import pytest

from lottery.config import Config
from lottery.db import Database
from namuroh import db

SETTINGS = db.Settings(dsn="db:1521/FREEPDB1", user="svc_lottery_app", password="SECRET", idle_timeout=60, wait=5)


def refused(code: str) -> oracledb.DatabaseError:
    return oracledb.DatabaseError(SimpleNamespace(full_code=code))


class Pool:
    """A pool that refuses with each error in turn, a code or its own, then
    opens."""

    def __init__(self, *errors: str | Exception) -> None:
        self.errors = list(errors)
        self.asked = 0

    async def acquire(self) -> str:
        self.asked += 1
        if self.errors:
            e = self.errors.pop(0)
            raise refused(e) if isinstance(e, str) else e
        return "a session"


def acquire(pool: Pool) -> object:
    return asyncio.run(db.acquire(cast(oracledb.AsyncConnectionPool, pool)))


def test_the_pools_settings() -> None:
    p = db.params(SETTINGS, 2)
    assert (p["min"], p["max"], p["increment"], p["timeout"], p["wait_timeout"]) == (0, 2, 1, 60, 5000)
    assert p["getmode"] == oracledb.POOL_GETMODE_TIMEDWAIT


def test_two_pools_add_up_to_the_cap() -> None:
    async def run() -> None:
        database = Database(Config(database=SETTINGS, schema="svc_lottery", pool_max=3, feed_url=None))
        assert (database.requests.max, database.background.max) == (2, 1)
        assert (database.requests.min, database.background.min) == (0, 0)
        assert (database.requests.timeout, database.background.timeout) == (60, 60)
        await database.close()

    asyncio.run(run())


@pytest.mark.parametrize("code", [   # ADR 0010's list
    "ORA-02391", "DPY-4011", "DPY-6005", "DPY-6000", "ORA-12516", "ORA-12519", "ORA-12520", "ORA-12523"])
def test_a_refused_session_is_retried(code: str) -> None:
    pool = Pool(code, code)
    assert acquire(pool) == "a session"
    assert pool.asked == 3


def test_a_failed_name_lookup_is_retried_too() -> None:
    """The driver raises it as it is, with no code."""
    pool = Pool(socket.gaierror(-2, "Name or service not known"))
    assert acquire(pool) == "a session"
    assert pool.asked == 2


def test_a_wrong_password_is_not(capsys: pytest.CaptureFixture[str]) -> None:
    pool = Pool("ORA-01017")
    with pytest.raises(db.Unavailable):
        acquire(pool)
    assert pool.asked == 1
    assert json.loads(capsys.readouterr().out)["error"] == "ORA-01017"


def test_the_retry_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db, "RETRY_FOR", 0.25)
    pool = Pool(*["ORA-02391"] * 20)
    with pytest.raises(db.Unavailable):
        acquire(pool)
    assert 2 <= pool.asked <= 4
