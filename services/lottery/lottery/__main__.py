"""`python -P -m lottery`: reads the rules, then listens. A service that
listens has its rules (ADR 0025, section 2); if they can't be read in time,
it exits 1, for its restart policy to start it again.

Two commands, run in its container beside it:
  feed-status   prints FEED AGE_HOURS STOPPED (job.Job.status), from the
                service's memory: no session, no credential. Exits 1 when the
                service doesn't answer or doesn't know yet
  feed-clear    ends a stop, once a person has looked at why (deploy/README.md)"""

from __future__ import annotations

import asyncio
import os
import signal
import sys

import oracledb
import uvicorn

from namuroh import db, liveness, log, loop
from namuroh.config import ConfigError

from .app import Api
from .clock import now_ms, written
from .config import Config
from .db import Database, Locked
from .feed import Fetcher
from .job import Job, due
from .rules import START_WITHIN, Cache

PORT = 8080
STOP_WITHIN = 5   # seconds for the requests in flight, inside Docker's 10


async def run(cache: Cache, job: Job, port: int = PORT, within: float = START_WITHIN) -> int:
    """Serves until SIGTERM or SIGINT. The exit code: 0 once stopped, 1 when
    the rules couldn't be read. (uvicorn exits 3 itself on a port in use.)"""
    running = asyncio.get_running_loop()
    running.set_exception_handler(log.loop_failed)
    # The container's process 1, which a signal with no handler doesn't stop:
    # uvicorn has its own only while it serves.
    stop = asyncio.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        running.add_signal_handler(s, stop.set)

    async def load() -> bool:
        if not await cache.load(within):
            return False
        # Tried once: GET /current's first answers have the jackpots, but the
        # rest doesn't wait for them.
        await job.refresh()
        return True

    loading = asyncio.create_task(load())
    stopping = asyncio.create_task(stop.wait())
    await asyncio.wait({loading, stopping}, return_when=asyncio.FIRST_COMPLETED)
    if stop.is_set():
        loading.cancel()
        log.info("stopped before listening")
        return 0
    if not loading.result():
        stopping.cancel()
        return 1

    server = uvicorn.Server(uvicorn.Config(
        Api(lambda: cache.rules, job.jackpots).application(), host="0.0.0.0", port=port, http="h11", ws="none",
        lifespan="off", log_config=None, access_log=False, server_header=False,
        timeout_graceful_shutdown=STOP_WITHIN))

    async def stop_server() -> None:
        await stop.wait()
        server.should_exit = True

    liveness.start(lambda: server.started and not server.should_exit, lines={"/feed": job.status})
    tasks = [stopping, *(asyncio.create_task(c) for c in (stop_server(), cache.keep(), job.keep(), loop.watch()))]
    await server.serve()
    for t in tasks:
        t.cancel()
    await job.closed()
    log.info("stopped")
    return 0


async def serve(cfg: Config) -> int:
    database = Database(cfg)
    cache = Cache(database.read)
    fetcher = None if cfg.feed_url is None else Fetcher(cfg.feed_url)
    try:
        return await run(cache, Job(database, lambda: cache.rules, fetcher))
    finally:
        await database.close()


def feed_status() -> int:
    line = liveness.ask("/feed")
    if line is None:
        print("the service doesn't answer, or hasn't read the feed's state yet", file=sys.stderr)
        return 1
    print(line)
    return 0


async def feed_clear(cfg: Config) -> int:
    database = Database(cfg)
    try:
        was = await database.clear()
    except Locked:
        print("the job is writing; try again", file=sys.stderr)
        return 1
    except (db.Unavailable, oracledb.Error) as e:
        print(f"not cleared: {db.code(e)}", file=sys.stderr)
        return 1
    finally:
        await database.close()
    if was.stopped_ms is None:
        print("not stopped: nothing to clear")
    else:
        asked = was.tried_ms is not None and was.tried_ms >= due(now_ms())
        print(f"cleared the stop of {written(was.stopped_ms)}: {was.stopped_why}")
        print("the next run is " + ("at the next 10:00 UTC" if asked else "within 10 minutes"))
    return 0


def main(args: list[str]) -> int:
    if args == ["feed-status"]:
        return feed_status()
    if args not in ([], ["feed-clear"]):
        print("usage: python -P -m lottery [feed-status | feed-clear]", file=sys.stderr)
        return 2
    log.take_over()
    try:
        cfg = Config.load(os.environ)
    except ConfigError as e:
        log.error("configuration", why=str(e))
        return 2
    if args:
        return asyncio.run(feed_clear(cfg))
    log.info("starting", port=PORT, pool_max=cfg.pool_max, idle_timeout=cfg.database.idle_timeout,
             feed="off" if cfg.feed_url is None else "on")
    return asyncio.run(serve(cfg))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
