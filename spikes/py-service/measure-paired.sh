#!/bin/sh
# The numbers a busy machine skews, taken in turns so each candidate's runs
# see the same machine: A, B, A, B, ... ROUNDS times (3 by default).
#   spikes/py-service/measure-paired.sh
# First the two pools alone (measure/fairness.py). Then each round, for each
# candidate:
#   - a cold start: from the container's start to its first answer and to
#     its first 200 from GET /games;
#   - memory 10 s after that: the cgroup's (docker stats) and the process's
#     own (VmRSS, and RssAnon, its private memory);
#   - a 30 s load, 8 workers, with the process's VmRSS and RssAnon sampled
#     every 0.5 s for the peak, and the runtime user's sessions every 0.2 s
#     (as SYSTEM, which also shows whether the database kept answering);
#   - the warnings the service logged meanwhile (no session in time; B's
#     event loop waking late);
#   - then the candidate stopped, which closes its pool, so the next one
#     starts with the cap free.
# The machine's 1-minute load average is recorded with each, and at the end
# how long the database's commits waited on its redo writes. measure.sh has
# the rest (the image, the pool's idle handback, chunked writes). Results in
# OUT (a temporary folder, kept), printed at the end. About 2 minutes a
# round. Its own Compose project, removed afterward.
set -eu
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
RUN_ID="paired-pyspike-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
ENV_FILE="$(mktemp)"
OUT="${OUT:-$(mktemp -d)}"
ROUNDS="${ROUNDS:-3}"
. "$ROOT/spikes/py-service/env.sh"
trap cleanup EXIT
trap 'exit 130' INT TERM
loadavg() { cut -d' ' -f1 /proc/loadavg; }
kb() { compose exec -T "$1" sh -c "grep -E '^$2:' /proc/1/status | tr -s ' \t' ' ' | cut -d' ' -f2"; }
# sessions.py's samples: the peak, and the longest gap between two samples.
summary() {
  sed -n 's/.*"t": \([0-9.]*\), "sessions": \([0-9]*\).*/\1 \2/p' "$1" |
    awk 'NR > 1 && $1 - t > gap { gap = $1 - t } { t = $1; n++; if ($2 > peak) peak = $2 }
         END { printf "peak %d, %d samples, longest gap %.2f s", peak, n, gap }'
}

write_env
compose --profile tools build -q migrate issuer measure pyspike-stdlib pyspike-starlette
compose up -d --quiet-pull --wait db issuer
compose run --rm -T migrate >/dev/null
echo "loadavg $(loadavg)" > "$OUT/fairness.jsonl"
compose run --rm -T measure /measure/fairness.py 20 >> "$OUT/fairness.jsonl"
compose up -d --no-start pyspike-stdlib pyspike-starlette

: > "$OUT/paired.txt"
for round in $(seq 1 "$ROUNDS"); do
  for c in stdlib starlette; do
    svc="pyspike-$c"
    url="http://$svc:8080"
    r="$OUT/$c.$round"
    before="$(loadavg)"
    since="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    compose run --rm -T measure /measure/first.py "$url" > "$r.first" &
    poller=$!
    until grep -q ready "$r.first" 2>/dev/null; do sleep 0.1; done
    compose start "$svc" >/dev/null
    wait "$poller"
    t0="$(date -d "$(docker inspect -f '{{.State.StartedAt}}' "$(compose ps -q "$svc")")" +%s%N)"
    set -- $(tail -1 "$r.first")
    start="$(( ($1 - t0) / 1000000 ))/$(( ($2 - t0) / 1000000 ))"

    sleep 10
    cid="$(compose ps -q "$svc")"
    idle="$(docker stats --no-stream --format '{{.MemUsage}}' "$cid" | cut -d/ -f1 | tr -d ' ')"
    idle="$idle cgroup, VmRSS $(kb "$svc" VmRSS) kB, RssAnon $(kb "$svc" RssAnon) kB"

    compose exec -T "$svc" sh -c 'while :; do grep -E "^(VmRSS|RssAnon):" /proc/1/status | tr -s " \t" " " | cut -d" " -f2 | tr "\n" " "; echo; sleep 0.5; done' > "$r.rss" 2>/dev/null &
    sampler=$!
    ( while :; do docker stats --no-stream --format '{{.MemUsage}}' "$cid"; done ) > "$r.stats" 2>/dev/null &
    stats=$!
    compose run --rm -T measure /measure/sessions.py 36 36 > "$r.sessions" &
    counter=$!
    compose run --rm -T measure /measure/load.py "$url" 30 8 > "$r.load"
    kill "$sampler" "$stats" 2>/dev/null || true
    wait "$sampler" "$stats" "$counter" 2>/dev/null || true
    compose logs --no-color --since "$since" "$svc" > "$r.log"
    peak="$(cut -d/ -f1 "$r.stats" | tr -d ' ' | sort -h | tail -1) cgroup, VmRSS $(sort -n -k1 "$r.rss" | tail -1 | cut -d' ' -f1) kB, RssAnon $(sort -n -k2 "$r.rss" | tail -1 | cut -d' ' -f2) kB"
    compose stop -t 10 "$svc" >/dev/null
    {
      echo "$c round $round (load average $before before, $(loadavg) after)"
      echo "  start ${start} ms; idle $idle"
      echo "  load $(cat "$r.load")"
      echo "  load peak $peak"
      echo "  sessions $(summary "$r.sessions")"
      echo "  logged: $(grep -c 'no database session' "$r.log" || true) without a session in time; event loop late, ms: $(grep -o '"event loop late", "ms": [0-9]*' "$r.log" | grep -o '[0-9][0-9]*$' | tr '\n' ' ')"
    } >> "$OUT/paired.txt"
  done
done

compose run --rm -T measure /measure/redo.py > "$OUT/redo.txt"
cat "$OUT/fairness.jsonl" "$OUT/paired.txt" "$OUT/redo.txt"
echo "results: $OUT"
