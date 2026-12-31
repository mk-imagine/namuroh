"""The process (lottery.__main__): what it reads before it listens, how it
stops, and what it writes."""

import json
import os
import signal
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

ENV = {"DB_DSN": "127.0.0.1:1/NONE", "DB_USER": "svc_lottery_app", "DB_PASSWORD": "SECRET", "DB_SCHEMA": "svc_lottery"}


def start(args: list[str], env: dict[str, str]) -> subprocess.Popen[str]:
    path = os.pathsep.join([os.environ.get("PYTHONPATH", ""), str(Path(__file__).parent)])
    return subprocess.Popen([sys.executable, "-P", *args], env={**os.environ, "PYTHONPATH": path, **env},
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def end(p: subprocess.Popen[str]) -> tuple[int, list[dict[str, object]]]:
    out, err = p.communicate(timeout=20)
    assert err == ""
    assert "SECRET" not in out
    return p.returncode, [json.loads(line) for line in out.splitlines()]


def ask(port: int, request: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(request)
        s.shutdown(socket.SHUT_WR)
        got = b""
        while chunk := s.recv(65536):
            got += chunk
        return got


def listening(port: int) -> bool:
    try:
        return b" 200 " in ask(port, b"GET / HTTP/1.0\r\n\r\n")
    except OSError:
        return False


def test_a_wrong_setting_exits_2() -> None:
    code, lines = end(start(["-m", "lottery"], {**ENV, "DB_SCHEMA": ""}))
    assert code == 2
    assert [(x["level"], x["msg"], x["why"]) for x in lines] == [("ERROR", "configuration", "DB_SCHEMA must be set")]


@pytest.mark.parametrize("args, code, says", [
    (["feed-status"], 1, "the service doesn't answer"),
    (["feed-clear"], 1, "not cleared: "),
    (["feed-stop"], 2, "usage:"),
    (["feed-clear", "now"], 2, "usage:"),
])
def test_a_command_that_cant(args: list[str], code: int, says: str) -> None:
    p = start(["-m", "lottery", *args], ENV)
    out, err = p.communicate(timeout=20)
    assert p.returncode == code and says in err and "SECRET" not in out + err


def test_no_database_is_not_listening_and_a_signal_stops_it() -> None:
    p = start(["-m", "lottery"], ENV)
    time.sleep(1.5)
    assert p.poll() is None and not listening(8081)
    p.send_signal(signal.SIGTERM)
    code, lines = end(p)
    assert code == 0
    assert lines[-1]["msg"] == "stopped before listening"


# The service over the tests' rows, on its real ports.
SERVES = """
    import asyncio, sys
    import rows
    from lottery.__main__ import run
    from lottery.job import Job
    from lottery.rules import Cache
    from namuroh import log
    log.take_over()
    async def fails():
        raise ValueError("SECRET")
    async def read():
        asyncio.create_task(fails())   # which no one awaits
        await asyncio.sleep({delay})
        return rows.tables({changes})
    cache = Cache(read)
    sys.exit(asyncio.run(run(cache, Job(None, lambda: cache.rules, None), within={within})))
"""


def serves(delay: float = 0, changes: str = "", within: float = 10) -> list[str]:
    return ["-c", textwrap.dedent(SERVES.format(delay=delay, changes=changes, within=within))]


def test_no_rules_in_time_exits_1() -> None:
    code, lines = end(start(serves(changes="rule_versions=[]", within=0.5), {}))
    assert code == 1
    assert lines[-1]["msg"] == "the rules couldn't be read"


def test_it_listens_once_it_has_the_rules_and_stops_on_a_signal() -> None:
    p = start(serves(delay=1), {})
    try:
        time.sleep(0.5)
        assert not listening(8081)
        until = time.monotonic() + 15
        while not listening(8081):
            assert time.monotonic() < until and p.poll() is None
            time.sleep(0.05)
        got = ask(8080, b"GET /games HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
        assert got.startswith(b"HTTP/1.1 200 ") and b"server:" not in got.lower()
        # uvicorn's own refusal and warnings are lines too.
        assert ask(8080, b"NOT HTTP\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        got = ask(8080, b"GET /games HTTP/1.1\r\nHost: x\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\n")
        assert got.startswith(b"HTTP/1.1 200 ")
        # Its own command beside it, in a process of its own.
        status = subprocess.run([sys.executable, "-P", "-m", "lottery", "feed-status"], capture_output=True, text=True)
        assert (status.returncode, status.stdout, status.stderr) == (0, "off 0 0\n", "")
    finally:
        p.send_signal(signal.SIGTERM)
    code, lines = end(p)
    assert code == 0
    messages = [x["msg"] for x in lines]
    listens = next(i for i, m in enumerate(messages) if str(m).startswith("Uvicorn running"))
    assert messages.index("rules read") < listens and messages[-1] == "stopped"
    assert "Invalid HTTP request received." in messages
    assert [x["error"] for x in lines if x.get("logger") == "asyncio"] == ["ValueError"]
