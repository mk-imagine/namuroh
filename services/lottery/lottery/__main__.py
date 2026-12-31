"""`python -P -m lottery`: reads the rules, then listens. A service that
listens has its rules (ADR 0025, section 2); if they can't be read in time,
it exits 1, for its restart policy to start it again."""

from __future__ import annotations

import asyncio
import os
import signal
import sys
from collections.abc import Awaitable, Callable

import uvicorn

from namuroh import liveness, log, loop
from namuroh.config import ConfigError

from .app import Api
from .config import Config
from .db import Database, Tables
from .rules import START_WITHIN, Cache

PORT = 8080
STOP_WITHIN = 5   # seconds for the requests in flight, inside Docker's 10


async def run(read: Callable[[], Awaitable[Tables]], port: int = PORT, within: float = START_WITHIN) -> int:
    """Serves until SIGTERM or SIGINT. The exit code: 0 once stopped, 1 when
    the rules couldn't be read. (uvicorn exits 3 itself on a port in use.)"""
    running = asyncio.get_running_loop()
    running.set_exception_handler(log.loop_failed)
    # The container's process 1, which a signal with no handler doesn't stop:
    # uvicorn has its own only while it serves.
    stop = asyncio.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        running.add_signal_handler(s, stop.set)

    cache = Cache(read)
    loading = asyncio.create_task(cache.load(within))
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
        Api(lambda: cache.rules).application(), host="0.0.0.0", port=port, http="h11", ws="none", lifespan="off",
        log_config=None, access_log=False, server_header=False, timeout_graceful_shutdown=STOP_WITHIN))

    async def stop_server() -> None:
        await stop.wait()
        server.should_exit = True

    liveness.start(lambda: server.started and not server.should_exit)
    tasks = [stopping, *(asyncio.create_task(c) for c in (stop_server(), cache.keep(), loop.watch()))]
    await server.serve()
    for t in tasks:
        t.cancel()
    log.info("stopped")
    return 0


async def serve(cfg: Config) -> int:
    database = Database(cfg)
    try:
        return await run(database.read)
    finally:
        await database.close()


def main() -> int:
    log.take_over()
    try:
        cfg = Config.load(os.environ)
    except ConfigError as e:
        log.error("configuration", why=str(e))
        return 2
    log.info("starting", port=PORT, pool_max=cfg.pool_max, idle_timeout=cfg.database.idle_timeout)
    return asyncio.run(serve(cfg))


if __name__ == "__main__":
    sys.exit(main())
