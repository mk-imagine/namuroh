#!/bin/sh
# The Rust pool's sessions in v$session, with the job and requests at once
# (py/measure.py). Settings from the environment:
#   DB_IDLE_TIMEOUT  the reaper's idle time, s (0: off, the crate alone)
#   JOB_EVERY        the job's interval, s
#   LOAD_S, IDLE_S   the load and idle phases, s
# Output: JSON lines on stdout. Its own Compose project, removed afterward.
set -eu
cd "$(dirname "$0")"
RUN_ID="quakes-spike-sessions-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
c() { docker compose -p "$RUN_ID" "$@"; }
# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() { c --profile tools down --volumes --remove-orphans --rmi local >/dev/null 2>&1 || true; }
trap cleanup EXIT
trap 'exit 130' INT TERM

c --profile tools build -q >&2
c up -d --quiet-pull --wait db issuer stub >&2
c run --rm -T setup >&2
c exec -T stub python -c "import urllib.request as u; u.urlopen(u.Request('http://localhost:9100/mode/big', method='POST'))"
c up -d quakes >&2
c run --rm -T measure
c logs --no-color quakes | grep -E 'wrote the feed|pool' >&2
