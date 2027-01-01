"""The stopgap's source, for the tests: answers in its shape
(feed.schema.json), every figure made up, and a server that gives them. No
test ever asks the real one."""

import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

# Each game's number there, its draw days (Monday is 0), and when its sales close.
GAMES = {"powerball": (12, (0, 2, 5), "19:00:00"), "mega-millions": (15, (1, 4), "19:45:00")}
JACKPOTS = {"powerball": (234_000_000, 101_000_000), "mega-millions": (87_000_000, 38_500_000)}


def draw_day(game_id: str, day: date, step: int) -> date:
    """The game's first draw day after a day, or before it with a step of -1."""
    day += timedelta(step)
    while day.weekday() not in GAMES[game_id][1]:
        day += timedelta(step)
    return day


def answer(game_id: str, now_ms: int, **changes: Any) -> dict[str, Any]:
    """The game's answer now, with its next draw's fields changed."""
    number, _, closes = GAMES[game_id]
    today = datetime.fromtimestamp(now_ms / 1000, UTC).date()
    coming, last = draw_day(game_id, today, 1), draw_day(game_id, today, -1)
    jackpot, cash = JACKPOTS[game_id]
    numbers = {str(i): {"Number": str(n), "IsSpecial": i == 5, "Name": None}
               for i, n in enumerate((3, 14, 25, 36, 47, 9))}
    return {
        "DrawGameId": number, "Name": game_id, "HasJackpot": True, "PreviousDraws": [],
        "NextDraw": {"DrawNumber": 1001, "DrawDate": f"{coming}T08:00:00", "DrawCloseDateTime": f"{coming}T{closes}",
                     # As the source writes an amount: 234000000.0.
                     "JackpotAmount": float(jackpot), "EstimatedCashValue": float(cash), "WinningNumbers": {},
                     "Prizes": {}} | changes,
        "MostRecentDraw": {"DrawNumber": 1000, "DrawDate": f"{last}T08:00:00", "WinningNumbers": numbers},
    }


def body(value: object) -> bytes:
    return json.dumps(value).encode()


NOT_IN: dict[str, Any] = {"JackpotAmount": None, "EstimatedCashValue": None}
CHALLENGE = b"<!DOCTYPE html><title>One moment</title><p>Checking your browser."


@dataclass(frozen=True)
class Reply:
    """One answer. With no body, the game's good one for now, `changes` made."""

    status: int = 200
    content: bytes | None = None
    headers: dict[str, str] = field(default_factory=dict)
    changes: dict[str, Any] = field(default_factory=dict)
    wait: float = 0        # seconds before it
    missing: int = 0       # bytes its length promises that never come
    stall: float = 0       # seconds between its headers and its body


@dataclass
class Source:
    """The server: what it answers, by game, or to every game, and what it was asked."""

    url: str
    replies: dict[str, list[Reply]] = field(default_factory=dict)   # the last is repeated
    asked: list[str] = field(default_factory=list)                  # the games, in order
    headers: list[dict[str, str]] = field(default_factory=list)
    most: int = 0          # requests in flight at once

    def answers(self, *replies: Reply, game: str = "") -> None:
        """What it answers from now on, to one game or to both."""
        for g in [game] if game else list(GAMES):
            self.replies[g] = list(replies)


@contextmanager
def source() -> Iterator[Source]:
    lock = threading.Lock()
    flying = 0

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            nonlocal flying
            game = next((g for g, (n, _, _) in GAMES.items() if self.path == f"/feed/{n}/1/1"), self.path)
            with lock:
                flying += 1
                it.most = max(it.most, flying)
                it.asked.append(game)
                it.headers.append(dict(self.headers.items()))
                left = it.replies.setdefault(game, [Reply()])
                reply = left.pop(0) if len(left) > 1 else left[0]
            try:
                time.sleep(reply.wait)
                self.give(game, reply)
            except OSError:
                pass   # it hung up first
            finally:
                with lock:
                    flying -= 1

        def give(self, game: str, reply: Reply) -> None:
            content = reply.content
            if content is None:
                content = body(answer(game, time.time_ns() // 1_000_000, **reply.changes))
            self.send_response(reply.status)
            self.send_header("Content-Length", str(len(content) + reply.missing))
            for name, value in reply.headers.items():
                self.send_header(name, value)
            self.end_headers()
            time.sleep(reply.stall)
            self.wfile.write(content)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    it = Source(f"http://127.0.0.1:{server.server_address[1]}/feed")
    # It looks for its shutdown this often: half a second a test, by default.
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    try:
        yield it
    finally:
        server.shutdown()
        server.server_close()
