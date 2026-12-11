#!/bin/bash
# S2 memory ladder: run sign-in bursts against the running keycloak service and
# record, per step, what memory depends on. Throwaway.
#
# Usage: ./ladder.sh <step>...   where a step is N x C, e.g. 200x10 1000x25
#   N sign-ins, C at a time. Each sign-in opens a new user session (none are
#   closed), so sessions accumulate across steps.
#
# Per step: the burst's own output (latency, peak heap, database sessions,
# user sessions), the container's peak memory sampled from its cgroup during
# the burst, then the heap still in use after a forced full GC (jcmd GC.run),
# which is what Keycloak actually retains.
set -eu
cd "$(dirname "$0")"

kc() { docker compose exec -T keycloak bash -c "$1"; }
JCMD='J=/usr/lib/jvm/jre-21/bin/jcmd; P=$($J -l | grep QuarkusEntryPoint | cut -d" " -f1)'
mib() { echo $(( $1 / 1048576 )); }

limit=$(kc 'cat /sys/fs/cgroup/memory.max')
echo "== container limit $(mib "$limit") MiB"

for step in "$@"; do
  n=${step%x*}; c=${step#*x}
  samples=$(mktemp)
  ( while :; do kc 'cat /sys/fs/cgroup/memory.current' >> "$samples" 2>/dev/null || true; sleep 0.3; done ) &
  sampler=$!
  echo "-- $n sign-ins, $c at a time"
  docker compose run --rm --no-deps check burst "$n" "$c" 2>&1 | grep -E '^(INFO|PASS|FAIL)' || true
  kill "$sampler" 2>/dev/null; wait "$sampler" 2>/dev/null || true
  peak=$(sort -n "$samples" | tail -1); rm -f "$samples"
  live=$(kc "$JCMD; \$J \$P GC.run >/dev/null; \$J \$P GC.heap_info" | grep -o 'used [0-9]*K' | head -1 | tr -dc 0-9)
  meta=$(kc "$JCMD; \$J \$P GC.heap_info" | grep -o 'Metaspace *used [0-9]*K' | tr -dc 0-9)
  now=$(kc 'cat /sys/fs/cgroup/memory.current')
  ooms=$(kc 'grep "^oom_kill " /sys/fs/cgroup/memory.events' | cut -d' ' -f2)
  echo "MEM container peak during burst $(mib "${peak:-0}") MiB of $(mib "$limit"); after full GC: heap $(( ${live:-0} / 1024 )) MiB, metaspace $(( ${meta:-0} / 1024 )) MiB, container $(mib "$now") MiB; oom_kill $ooms"
done
docker compose run --rm --no-deps check db 2>&1 | grep -E '^INFO' || true
