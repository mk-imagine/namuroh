"""One JSON object a line on stdout, as the other services write them:
{"time": ..., "level": "INFO", "msg": ..., ...fields}, and nothing written
anywhere else (ADR 0008, "One log format"). Callers pass reasons and counts,
never a token, a password, a request's body or a query's values (ADR 0007,
item 12)."""

import asyncio
import json
import logging
import sys
import threading
import time
import traceback
from pathlib import PurePath
from types import TracebackType
from typing import Any

FRAMES = 5   # of a failure's traceback, the innermost


def _now() -> str:
    t = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t % 1 * 1000):03d}Z"


def _write(level: str, msg: str, fields: dict[str, object]) -> None:
    line = {"time": _now(), "level": level, "msg": msg, **fields}
    sys.stdout.write(json.dumps(line, default=str) + "\n")
    sys.stdout.flush()


def info(msg: str, **fields: object) -> None:
    _write("INFO", msg, fields)


def warn(msg: str, **fields: object) -> None:
    _write("WARN", msg, fields)


def error(msg: str, **fields: object) -> None:
    _write("ERROR", msg, fields)


def failure(e: BaseException) -> dict[str, object]:
    """What an unexpected failure is and where it was raised, as a line's
    fields. Never its message, which may quote what a request sent."""
    frames = traceback.extract_tb(e.__traceback__)[-FRAMES:]
    at = " > ".join(f"{PurePath(f.filename).name}:{f.lineno}" for f in frames)
    return {"error": type(e).__name__, "at": at}


class Lines(logging.Handler):
    """The libraries' own log records, as lines like the service's."""

    def emit(self, record: logging.LogRecord) -> None:
        level = "ERROR" if record.levelno >= logging.ERROR else "WARN" if record.levelno >= logging.WARNING else "INFO"
        try:
            msg = record.getMessage()
        except (TypeError, ValueError):   # its arguments don't fit its format
            msg = str(record.msg)
        fields: dict[str, object] = {"logger": record.name}
        if record.exc_info and record.exc_info[1] is not None:
            fields |= failure(record.exc_info[1])
        _write(level, msg, fields)


def loop_failed(loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
    """The event loop's exception handler: a task that failed with no one
    awaiting it, or a callback that raised. asyncio's own writes the failed
    task out, its exception's message included."""
    e = context.get("exception")
    error(str(context.get("message", "the event loop failed")), logger="asyncio",
          **(failure(e) if isinstance(e, BaseException) else {}))


def take_over() -> None:
    """Sends everything Python would write by itself through this module:
    each library's logger (uvicorn's at INFO, the rest from WARNING up),
    warnings, and an exception no one caught, on any thread. Without it,
    uvicorn's lines reach Python's last-resort handler, plain text on
    stderr. The event loop's handler is set where the loop runs."""
    logging.raiseExceptions = False
    logging.captureWarnings(True)
    root = logging.getLogger()
    root.handlers[:] = [Lines()]
    root.setLevel(logging.WARNING)
    logging.getLogger("uvicorn").setLevel(logging.INFO)

    def uncaught(kind: type[BaseException], e: BaseException, tb: TracebackType | None) -> None:
        error("uncaught", **failure(e))

    def in_thread(args: threading.ExceptHookArgs) -> None:
        if args.exc_value is not None:
            error("uncaught in a thread", **failure(args.exc_value))

    def unraisable(args: "sys.UnraisableHookArgs") -> None:
        if args.exc_value is not None:
            error("uncaught where nothing can catch it", **failure(args.exc_value))

    sys.excepthook = uncaught
    threading.excepthook = in_thread
    sys.unraisablehook = unraisable
