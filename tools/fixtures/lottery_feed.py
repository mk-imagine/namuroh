"""Local only: a stand-in for the JSON the California Lottery's own pages
load, so the local stack, CI and the tests never ask the real one (ADR 0025,
section 5). compose.yaml's `lottery-feed` runs it in the migrate image, never
in a release: deploy/release/compose.yaml has no such service, and names the
real address.

GET BASE/12/1/1 (Powerball) and BASE/15/1/1 (Mega Millions), the real ones'
own paths, answer in their shape, traps included, with the fields the service
reads and a few it doesn't. Every figure is made up. The next draw is the
game's first draw day after today in UTC, so its sales are always still open.
Anything else is 404.

LOTTERY_FEED_ANSWER, read at start, sets what it answers instead (README of
services/lottery): 403, 429, 500 or 302, that status; `challenge`, a page in
the JSON's place; `changed`, a shape the schema refuses; `not-in`, a next
draw whose jackpot isn't in yet. It logs each request, so a test, or a person,
can count them.
"""
import json
import os
import sys
import time
from datetime import UTC, date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ANSWERS = ("good", "302", "403", "429", "500", "challenge", "changed", "not-in")
ANSWER = os.environ.get("LOTTERY_FEED_ANSWER") or "good"
BASE = "/api/DrawGameApi/DrawGamePastDrawResults"
# Each game's draw days (Monday is 0), when its sales close, in Pacific time,
# its jackpot and cash value, and the last draw's numbers, the special one last.
GAMES = {
    "12": ("Powerball", (0, 2, 5), "19:00:00", 234_000_000, 101_000_000, (3, 14, 25, 36, 47, 9)),
    "15": ("Mega Millions", (1, 4), "19:45:00", 87_000_000, 38_500_000, (6, 17, 28, 39, 50, 12)),
}


def draw_day(days: tuple[int, ...], day: date, step: int) -> date:
    day += timedelta(step)
    while day.weekday() not in days:
        day += timedelta(step)
    return day


def answer(number: str, today: date) -> dict:
    name, days, closes, jackpot, cash, numbers = GAMES[number]
    coming, last = draw_day(days, today, 1), draw_day(days, today, -1)
    not_in = ANSWER == "not-in"
    body = {
        "DrawGameId": int(number),
        "Name": name,
        "HasJackpot": True,
        "NextDraw": {
            "DrawNumber": 1001, "DrawDate": f"{coming}T08:00:00", "DrawCloseDateTime": f"{coming}T{closes}",
            # Written as the source writes an amount: 234000000.0.
            "JackpotAmount": None if not_in else float(jackpot),
            "EstimatedCashValue": None if not_in else float(cash),
            "WinningNumbers": {}, "Prizes": {}},
        "MostRecentDraw": {
            "DrawNumber": 1000, "DrawDate": f"{last}T08:00:00",
            "WinningNumbers": {str(i): {"Number": str(n), "IsSpecial": i == 5, "Name": None}
                               for i, n in enumerate(numbers)}},
        "PreviousDraws": [],
    }
    if ANSWER == "changed":
        body["NextDraw"]["Jackpot"] = body["NextDraw"].pop("JackpotAmount")
    return body


class Feed(BaseHTTPRequestHandler):
    def do_GET(self):
        number = self.path.removeprefix(f"{BASE}/").removesuffix("/1/1")
        if self.path != f"{BASE}/{number}/1/1" or number not in GAMES:
            return self.answer(404, b"not found\n", "text/plain")
        print(f"asked for {GAMES[number][0]}; answered {ANSWER}", flush=True)
        if ANSWER.isdigit():
            return self.answer(int(ANSWER), b"", "text/plain")
        if ANSWER == "challenge":
            return self.answer(200, b"<!DOCTYPE html><title>One moment</title>", "text/html")
        body = answer(number, datetime.fromtimestamp(time.time(), UTC).date())
        self.answer(200, json.dumps(body).encode(), "application/json")

    def answer(self, status, body, ctype):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if status == 302:
            self.send_header("Location", "/")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if ANSWER not in ANSWERS:
    sys.exit(f"LOTTERY_FEED_ANSWER must be one of {', '.join(ANSWERS)}, not {ANSWER!r}")
ThreadingHTTPServer(("0.0.0.0", 9100), Feed).serve_forever()
