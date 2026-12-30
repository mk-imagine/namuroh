"""The event loop's watch (ADR 0008, "Nothing blocking on the event loop"):
it logs when the loop wakes more than half a second late, so a blocked loop
shows in the log as itself, not as a slow database."""

import asyncio

from . import log

EVERY = 0.1   # seconds between wakes
LATE = 0.5    # seconds late that are worth a line


async def watch() -> None:
    loop = asyncio.get_running_loop()
    while True:
        slept_at = loop.time()
        await asyncio.sleep(EVERY)
        late = loop.time() - slept_at - EVERY
        if late > LATE:
            log.warn("event loop late", ms=round(late * 1000))
