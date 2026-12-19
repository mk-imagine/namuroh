#!/bin/sh
# The fetch job against the stand-in feed (py/e2e.py), then how fast the
# service stops on SIGTERM: idle, and with a fetch hanging. Its own Compose
# project, removed afterward.
set -eu
cd "$(dirname "$0")"
RUN_ID="quakes-spike-e2e-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
c() { docker compose -p "$RUN_ID" "$@"; }
# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() { c --profile tools down --volumes --remove-orphans --rmi local >/dev/null 2>&1 || true; }
trap cleanup EXIT
trap 'exit 130' INT TERM

c --profile tools build -q
c up -d --quiet-pull --wait db issuer stub
c run --rm -T setup
JOB_EVERY=5 c up -d quakes
status=0
c run --rm -T e2e || status=$?
c logs --no-color quakes | grep -E '"wrote the feed"|fetch failed|304' | sed -n '1,4p;$p'

stop_ms() {
  s=$(date +%s%N); c stop -t 10 quakes >/dev/null; e=$(date +%s%N)
  echo "$1: docker stop took $(( (e - s) / 1000000 )) ms"
  c logs --no-color quakes | grep -E '"stopping|stopped' | tail -2
}
stop_ms "idle"
c exec -T stub python -c "import urllib.request as u; u.urlopen(u.Request('http://localhost:9100/mode/slow', method='POST'))"
JOB_EVERY=5 c up -d quakes
sleep 12   # the job's fetch is now waiting on the slow stub
stop_ms "a fetch in flight"
exit "$status"
