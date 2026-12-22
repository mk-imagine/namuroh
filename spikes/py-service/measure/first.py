"""Polls a starting service every 10 ms and prints, as epoch nanoseconds,
when it first answered at all (GET /games/Not-An-ID, which its checks
refuse with 400 and no database session) and when it first served GET
/games with 200 (its first database session). Prints "ready" first, once
it's polling.

  python -P /measure/first.py BASE_URL"""

import sys
import time
import urllib.error
import urllib.request


def first(url: str, want) -> int:
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                status = r.status
        except urllib.error.HTTPError as e:
            status = e.code
        except OSError:
            status = None
        if status is not None and want(status):
            return time.time_ns()
        time.sleep(0.01)
    raise SystemExit(f"no answer from {url}")


def main():
    base = sys.argv[1]
    print("ready", flush=True)
    answered = first(base + "/games/Not-An-ID", lambda s: True)
    served = first(base + "/games", lambda s: s == 200)
    print(answered, served, flush=True)


if __name__ == "__main__":
    main()
