"""The pool, ADR 0010's Python row, and the queries: python-oracledb in thin
mode (no Instant Client), minimum 0, maximum the runtime user's profile cap,
increment 1, idle sessions closed after DB_IDLE_TIMEOUT (60 s: python-oracledb's
default, 0, keeps them, #193), and a request waiting DB_REQUEST_WAIT for a
session (TIMEDWAIT), then 503.

A refused session (ORA-02391 at the cap, DPY-4011 or DPY-6005 when the
database is full, #193) is retried with backoff for about 3 s, then 503; a
wrong password, a locked or expired account, or no create session isn't
(ADR 0002). Releasing a connection to the pool rolls back what it didn't
commit.

Two pools with the same settings: Pool for the threaded candidate, AsyncPool
for the asyncio one. The SQL is shared."""

from __future__ import annotations

import asyncio
import time

import oracledb

from . import log

RETRIED = {"ORA-02391", "DPY-4011", "DPY-6005", "DPY-6000", "ORA-12516", "ORA-12519", "ORA-12520", "ORA-12523"}
RETRY_FOR = 3.0
STAMP = """to_char(sys_extract_utc(created_at), 'YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"')"""


class Unavailable(Exception):
    """No session in time: the database refused, or the pool stayed full."""


def _code(e: oracledb.Error) -> str:
    err = e.args[0] if e.args else None
    return getattr(err, "full_code", "") or ""


def _params(cfg) -> dict:
    return dict(user=cfg.user, password=cfg.password, dsn=cfg.dsn,
                min=0, max=cfg.pool_max, increment=1, timeout=cfg.idle_timeout,
                getmode=oracledb.POOL_GETMODE_TIMEDWAIT, wait_timeout=cfg.request_wait * 1000)


class Sql:
    def __init__(self, schema: str):
        s = schema
        self.games = (f"select id, name, price from {s}.games "
                      "where (:max_price is null or price <= :max_price) order by id fetch first :lim rows only")
        self.game = f"select id, name, price from {s}.games where id = :id"
        self.picks = (f"select id, game_id, label, quantity, amount, {STAMP} from {s}.picks "
                      "where namuroh_uid = :owner order by id desc fetch first 100 rows only")
        self.insert = (f"insert into {s}.picks (namuroh_uid, game_id, label, quantity, amount) "
                       "values (:owner, :game_id, :label, :quantity, :amount) returning id into :new_id")
        self.stamp = f"select {STAMP} from {s}.picks where id = :id"


def game(row) -> dict:
    return {"id": row[0], "name": row[1], "price": row[2]}


def pick(row) -> dict:
    return {"id": int(row[0]), "game_id": row[1], "label": row[2], "quantity": int(row[3]),
            "amount": row[4], "created_at": row[5]}


class Pool:
    """The threaded candidate's pool."""

    def __init__(self, cfg):
        self.pool = oracledb.create_pool(**_params(cfg))
        self.sql = Sql(cfg.schema)

    def _acquire(self):
        start, wait = time.monotonic(), 0.1
        while True:
            try:
                return self.pool.acquire()
            except oracledb.Error as e:
                code = _code(e)
                if code not in RETRIED or time.monotonic() - start > RETRY_FOR:
                    log.warn("no database session", error=code or type(e).__name__)
                    raise Unavailable(code) from None
                log.info("database session refused; retrying", error=code)
                time.sleep(wait)
                wait = min(wait * 2, 0.8)

    def games(self, limit: int, max_price: float | None) -> list[dict]:
        with self._acquire() as conn, conn.cursor() as cur:
            cur.execute(self.sql.games, max_price=max_price, lim=limit)
            return [game(r) for r in cur.fetchall()]

    def game(self, game_id: str) -> dict | None:
        with self._acquire() as conn, conn.cursor() as cur:
            cur.execute(self.sql.game, id=game_id)
            row = cur.fetchone()
            return game(row) if row else None

    def picks(self, uid: str) -> list[dict]:
        with self._acquire() as conn, conn.cursor() as cur:
            cur.execute(self.sql.picks, owner=uid)
            return [pick(r) for r in cur.fetchall()]

    def save(self, uid: str, p) -> dict:
        with self._acquire() as conn, conn.cursor() as cur:
            new_id = cur.var(oracledb.DB_TYPE_NUMBER)
            cur.execute(self.sql.insert, owner=uid, game_id=p.game_id, label=p.label,
                        quantity=p.quantity, amount=p.amount, new_id=new_id)
            conn.commit()
            pid = int(new_id.getvalue()[0])
            cur.execute(self.sql.stamp, id=pid)
            (stamp,) = cur.fetchone()
        return {"id": pid, "game_id": p.game_id, "label": p.label, "quantity": p.quantity,
                "amount": p.amount, "created_at": stamp}

    def close(self) -> None:
        self.pool.close(force=True)


class AsyncPool:
    """The asyncio candidate's pool: the same settings, on create_pool_async."""

    def __init__(self, cfg):
        self.pool = oracledb.create_pool_async(**_params(cfg))
        self.sql = Sql(cfg.schema)

    async def _acquire(self):
        start, wait = time.monotonic(), 0.1
        while True:
            try:
                return await self.pool.acquire()
            except oracledb.Error as e:
                code = _code(e)
                if code not in RETRIED or time.monotonic() - start > RETRY_FOR:
                    log.warn("no database session", error=code or type(e).__name__)
                    raise Unavailable(code) from None
                log.info("database session refused; retrying", error=code)
                await asyncio.sleep(wait)
                wait = min(wait * 2, 0.8)

    async def games(self, limit: int, max_price: float | None) -> list[dict]:
        async with await self._acquire() as conn:
            cur = conn.cursor()
            await cur.execute(self.sql.games, max_price=max_price, lim=limit)
            return [game(r) for r in await cur.fetchall()]

    async def game(self, game_id: str) -> dict | None:
        async with await self._acquire() as conn:
            cur = conn.cursor()
            await cur.execute(self.sql.game, id=game_id)
            row = await cur.fetchone()
            return game(row) if row else None

    async def picks(self, uid: str) -> list[dict]:
        async with await self._acquire() as conn:
            cur = conn.cursor()
            await cur.execute(self.sql.picks, owner=uid)
            return [pick(r) for r in await cur.fetchall()]

    async def save(self, uid: str, p) -> dict:
        async with await self._acquire() as conn:
            cur = conn.cursor()
            new_id = cur.var(oracledb.DB_TYPE_NUMBER)
            await cur.execute(self.sql.insert, owner=uid, game_id=p.game_id, label=p.label,
                              quantity=p.quantity, amount=p.amount, new_id=new_id)
            await conn.commit()
            pid = int(new_id.getvalue()[0])
            await cur.execute(self.sql.stamp, id=pid)
            (stamp,) = await cur.fetchone()
        return {"id": pid, "game_id": p.game_id, "label": p.label, "quantity": p.quantity,
                "amount": p.amount, "created_at": stamp}

    async def close(self) -> None:
        await self.pool.close(force=True)
