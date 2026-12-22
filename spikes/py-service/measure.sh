#!/bin/sh
# The measurements behind the README's comparison, for each candidate:
#   spikes/py-service/measure.sh [stdlib] [starlette]     (both by default)
# Oracle Free with the migrations applied, once; then for each candidate:
#   - the image's size: its files, gzipped, and as Docker gives it;
#   - 5 cold starts: from the container's start to its first answer (a 400
#     from the ID check, no database) and to its first 200 from GET /games
#     (its first session);
#   - memory idle, and its peak under the load (docker stats, and the
#     process's own VmRSS and VmHWM);
#   - the pool, counted as #193 did: 8 workers for 30 s at a cap of 3, then
#     IDLE seconds untouched, one request, IDLE seconds more (150 s each by
#     default: the idle timeout is 60 s, and a session can last twice that);
#   - a write sent chunked, as the gateway sends it.
# Results in OUT (a temporary folder, kept), printed at the end. About 8
# minutes a candidate. Its own Compose project, removed afterward.
set -eu
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
RUN_ID="measure-pyspike-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
ENV_FILE="$(mktemp)"
OUT="${OUT:-$(mktemp -d)}"
IDLE="${IDLE:-150}"
CANDIDATES="${*:-stdlib starlette}"
. "$ROOT/spikes/py-service/env.sh"
trap cleanup EXIT
trap 'exit 130' INT TERM
mb() { awk -v b="$1" 'BEGIN { printf "%.1f", b / 1000000 }'; }

write_env
compose --profile tools build -q migrate issuer measure
for c in $CANDIDATES; do compose build -q "pyspike-$c"; done
compose up -d --quiet-pull --wait db issuer
compose run --rm -T migrate >/dev/null
compose run --rm -T measure /measure/regexp.py > "$OUT/oracle-regexp.txt"

for c in $CANDIDATES; do
  svc="pyspike-$c"
  url="http://$svc:8080"
  r="$OUT/$c"
  mkdir -p "$r"
  image="$RUN_ID-$svc"
  {
    # The files themselves (du of the root), what a pull moves (gzipped), and
    # Docker's own figure, which counts more than the files with the
    # containerd image store.
    files() { docker run --rm --network none --entrypoint sh "$1" -c 'du -sxb / 2>/dev/null | cut -f1'; }
    echo "image $(mb "$(files "$image")") MB of files," \
      "$(mb "$(docker save "$image" | gzip -c | wc -c)") MB gzipped," \
      "$(mb "$(docker image inspect -f '{{.Size}}' "$image")") MB by docker image inspect"
    base="python@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d"
    echo "base $(mb "$(files "$base")") MB of files"
    echo "packages $(mb "$(docker run --rm --entrypoint du "$image" -sb /app/deps | cut -f1)") MB," \
      "$(docker run --rm --entrypoint sh "$image" -c 'ls -d /app/deps/*.dist-info | wc -l') distributions"
  } > "$r/image.txt"

  # Cold starts: the poller first, then the container's start.
  compose up -d --no-start "$svc"
  : > "$r/starts.txt"
  for i in 1 2 3 4 5; do
    compose stop -t 10 "$svc" >/dev/null 2>&1 || true
    fifo="$r/first.$i"
    compose run --rm -T measure /measure/first.py "$url" > "$fifo" &
    poller=$!
    until grep -q ready "$fifo" 2>/dev/null; do sleep 0.1; done
    compose start "$svc" >/dev/null
    wait "$poller"
    started="$(docker inspect -f '{{.State.StartedAt}}' "$(compose ps -q "$svc")")"
    t0="$(date -d "$started" +%s%N)"
    set -- $(tail -1 "$fifo")
    echo "$(( ($1 - t0) / 1000000 )) $(( ($2 - t0) / 1000000 ))" >> "$r/starts.txt"
  done
  compose up -d --wait "$svc"

  # Memory, idle: the cgroup's, and the process's own.
  sleep 10
  pid1() { compose exec -T "$svc" sh -c "grep -E '^(VmRSS|VmHWM)' /proc/1/status | tr -s ' \t' ' ' | tr '\n' ' '"; }
  echo "idle: $(docker stats --no-stream --format '{{.MemUsage}}' "$(compose ps -q "$svc")") cgroup; $(pid1)" > "$r/memory.txt"

  # The pool: sessions counted throughout, by two counters, each timed from
  # its own phase so a slow container start can't cut one short: the load
  # (at 2 s, for 30 s) and IDLE seconds after it; then one request and IDLE
  # seconds after that.
  : > "$r/sessions.jsonl"
  compose run --rm -T measure /measure/sessions.py "$((2 + 30 + IDLE))" 35 >> "$r/sessions.jsonl" &
  counter=$!
  sleep 2
  ( while :; do docker stats --no-stream --format '{{.MemUsage}}' "$(compose ps -q "$svc")"; done ) > "$r/stats-load.txt" 2>/dev/null &
  stats=$!
  compose run --rm -T measure /measure/load.py "$url" 30 8 > "$r/load.json"
  kill "$stats" 2>/dev/null || true
  echo "load: peak $(sort -h "$r/stats-load.txt" | tail -1 | cut -d/ -f1) cgroup; $(pid1)" >> "$r/memory.txt"
  wait "$counter"
  compose run --rm -T measure /measure/sessions.py "$((5 + IDLE))" 5 >> "$r/sessions.jsonl" &
  counter=$!
  sleep 5
  compose run --rm -T measure /measure/load.py "$url" once > "$r/once.json"
  wait "$counter"
  compose run --rm -T measure /measure/chunked.py "$url" > "$r/chunked.txt" || true
  compose logs --no-color "$svc" > "$r/service.log"
  compose rm -s -f "$svc" >/dev/null
done

chmod -R a+rX "$OUT"
cat "$OUT/oracle-regexp.txt"
compose run --rm -T -v "$OUT:/out:ro" measure /measure/report.py /out $CANDIDATES
echo "results: $OUT"
