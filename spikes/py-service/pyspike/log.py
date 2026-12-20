"""One JSON object a line on stdout, as the other services write them:
{"time": ..., "level": "INFO", "msg": ..., ...fields}. Callers pass reasons
and counts, never a token, a password or a request's body (ADR 0007, item 12)."""

import json
import sys
import time


def _now() -> str:
    t = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t % 1 * 1000):03d}Z"


def _write(level: str, msg: str, fields: dict) -> None:
    line = {"time": _now(), "level": level, "msg": msg, **fields}
    sys.stdout.write(json.dumps(line, default=str) + "\n")
    sys.stdout.flush()


def info(msg: str, **fields) -> None:
    _write("INFO", msg, fields)


def warn(msg: str, **fields) -> None:
    _write("WARN", msg, fields)


def error(msg: str, **fields) -> None:
    _write("ERROR", msg, fields)
