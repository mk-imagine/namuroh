#!/bin/sh
# The conformance suite against the spike, with its two additions
# (conformance/), then the log check (ADR 0007, item 12), as
# tools/conformance/run.sh does. Its own Compose project, removed afterward.
#   spikes/quakes/run-conformance.sh [pytest arguments]
# SKIP_SCHEMA_CHECK=1 runs the mutation: the generated types alone.
set -eu
cd "$(dirname "$0")"
RUN_ID="quakes-spike-conf-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
SENT="$(mktemp)"
LOG="$(mktemp)"
c() { docker compose -p "$RUN_ID" "$@"; }
# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() {
  [ -z "${KEEP_LOG:-}" ] || cp "$LOG" "$KEEP_LOG"
  c --profile tools down --volumes --remove-orphans --rmi local >/dev/null 2>&1 || true
  rm -f "$SENT" "$LOG"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

c --profile tools build -q
c up -d --quiet-pull --wait db issuer stub
c run --rm -T setup
c up -d quakes
status=0
c run --rm -T suite "$@" || status=$?

c run --rm -T --entrypoint cat suite /keys/sent-tokens.txt | sort -u | grep -v '^$' > "$SENT" || true
c logs --no-color quakes > "$LOG"
if [ -s "$SENT" ] && grep -F -q -f "$SENT" "$LOG"; then
  echo "FAIL: the log holds a token the suite sent (ADR 0007, item 12)" >&2
  status=1
else
  echo "ok: the log holds none of the $(wc -l < "$SENT") tokens the suite sent"
fi
exit "$status"
