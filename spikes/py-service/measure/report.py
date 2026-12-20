"""measure.sh's report, from its results folder: per candidate, the image,
the starts, memory, the load, and the pool's sessions as #193 tabled them.

  python -P /measure/report.py OUT stdlib starlette"""

import json
import statistics
import sys
from pathlib import Path


def sessions(folder: Path):
    samples = sorted((json.loads(line) for line in (folder / "sessions.jsonl").read_text().splitlines() if line.strip()),
                     key=lambda s: s["t"])
    load = json.loads((folder / "load.json").read_text())
    once = json.loads((folder / "once.json").read_text())
    start = [s["sessions"] for s in samples if s["t"] < load["start"]]
    during = [s["sessions"] for s in samples if load["start"] <= s["t"] <= load["end"]]
    idle = [s for s in samples if load["end"] < s["t"] < once["t"]]
    after = [s for s in samples if s["t"] > once["t"]]

    def fell(phase, since):
        """Seconds from the last request to the first sample at 0, and what was held just before."""
        zero = next((s["t"] - since for s in phase if s["sessions"] == 0), None)
        held = max((s["sessions"] for s in phase[:3]), default=None)
        return held, zero

    held, zero = fell(idle, load["end"])
    held2, zero2 = fell(after, once["t"])
    return {"start": max(start, default=None), "peak": max(during, default=None),
            "idle_held": held, "idle_zero_s": zero, "once_held": held2, "once_zero_s": zero2,
            "once": once, "load": load}


def main():
    out = Path(sys.argv[1])
    for c in sys.argv[2:]:
        f = out / c
        print(f"\n== {c}")
        print((f / "image.txt").read_text().strip())
        starts = [tuple(map(int, line.split())) for line in (f / "starts.txt").read_text().splitlines() if line.strip()]
        a, s = [x[0] for x in starts], [x[1] for x in starts]
        print(f"cold starts (ms, container start to first answer / first 200 from GET /games): "
              f"{', '.join(f'{x}/{y}' for x, y in starts)}; median {statistics.median(a):.0f}/{statistics.median(s):.0f}")
        print((f / "memory.txt").read_text().strip())
        p = sessions(f)
        ld = p["load"]
        print(f"load: {ld['requests']} requests in 30 s ({ld['per_second']}/s), statuses {ld['statuses']}, "
              f"p50 {ld['p50_ms']} ms, p95 {ld['p95_ms']} ms, max {ld['max_ms']} ms")

        def fmt(x):
            return "never" if x is None else f"{x:.0f} s"
        print(f"sessions: start {p['start']}; load peak {p['peak']}; idle {p['idle_held']}, "
              f"0 at {fmt(p['idle_zero_s'])} after the last request; one request "
              f"({p['once']['status']}, {p['once']['ms']} ms): {p['once_held']}, 0 at {fmt(p['once_zero_s'])}")
        print("chunked:", (f / "chunked.txt").read_text().strip().splitlines()[-1])


if __name__ == "__main__":
    main()
