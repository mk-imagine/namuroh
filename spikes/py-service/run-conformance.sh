#!/bin/sh
# tools/conformance/run.sh, for the spike: the whole suite against one
# candidate, then the log check (ADR 0007, item 12). run.sh takes its
# services from tools/conformance/services/, which a spike stays out of.
#   spikes/py-service/run-conformance.sh stdlib|starlette [pytest arguments]
# SKIP_SCHEMA_CHECK=1 runs the mutation: the generated msgspec types alone.
# Its own Compose project, removed afterward. Needs only Docker.
set -eu
[ $# -ge 1 ] || { echo "usage: run-conformance.sh stdlib|starlette [pytest arguments]" >&2; exit 2; }
SERVICE="pyspike-$1"; shift
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
RUN_ID="conformance-pyspike-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
ENV_FILE="$(mktemp)"
SENT="$(mktemp)"
LOG="$(mktemp)"
. "$ROOT/spikes/py-service/env.sh"
trap 'cleanup; rm -f "$SENT" "$LOG"' EXIT
trap 'exit 130' INT TERM

write_env
echo "PYSPIKE_SERVICE=$SERVICE" >> "$ENV_FILE"
echo "SKIP_SCHEMA_CHECK=${SKIP_SCHEMA_CHECK:-0}" >> "$ENV_FILE"
compose --profile tools build -q migrate issuer suite "$SERVICE"
compose up -d --quiet-pull --wait db issuer
compose run --rm -T migrate >/dev/null
compose up -d --wait "$SERVICE"
status=0
compose run --rm -T suite "$@" || status=$?

compose run --rm -T --entrypoint cat suite /keys/sent-tokens.txt | sort -u | grep -v '^$' > "$SENT" || true
compose logs --no-color "$SERVICE" > "$LOG"
[ -z "${KEEP_LOG:-}" ] || cp "$LOG" "$KEEP_LOG"
if [ -s "$SENT" ] && grep -F -q -f "$SENT" "$LOG"; then
  echo "FAIL: $SERVICE's log holds a token the suite sent (ADR 0007, item 12)" >&2
  status=1
else
  echo "ok: $SERVICE's log holds none of the $(wc -l < "$SENT") tokens the suite sent"
fi
exit "$status"
