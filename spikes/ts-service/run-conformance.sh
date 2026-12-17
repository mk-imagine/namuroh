#!/bin/sh
# tools/conformance/run.sh, for the spike: the whole suite, token and body
# checks, then the log check (ADR 0007, item 12). run.sh takes its services
# from tools/conformance/services/, which a spike stays out of.
#   spikes/ts-service/run-conformance.sh [pytest arguments]
set -eu
cd "$(dirname "$0")"
ROOT="$(cd ../.. && pwd)"
SERVICE=ts-service
RUN_ID="conformance-ts-spike-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
ENV_FILE="$(mktemp)"
SENT="$(mktemp)"
LOG="$(mktemp)"
compose() {
  docker compose --project-directory "$ROOT" -f "$ROOT/compose.yaml" -f "$ROOT/spikes/ts-service/conformance.yaml" \
    -p "$RUN_ID" --env-file "$ENV_FILE" "$@"
}
# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() {
  [ -z "${KEEP_LOG:-}" ] || cp "$LOG" "$KEEP_LOG"
  compose --profile tools down --volumes --remove-orphans --rmi local >/dev/null 2>&1 || true
  rm -f "$ENV_FILE" "$SENT" "$LOG"
  rm -rf "${ENV_FILE:?}.d"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

../../tools/stack.sh env "$ENV_FILE"
compose --profile tools build -q migrate issuer suite "$SERVICE"
compose up -d --quiet-pull --wait db issuer
compose run --rm -T migrate >/dev/null
compose up -d "$SERVICE"
status=0
compose run --rm -T suite "$@" || status=$?

compose run --rm -T --entrypoint cat suite /keys/sent-tokens.txt | sort -u | grep -v '^$' > "$SENT" || true
compose logs --no-color "$SERVICE" > "$LOG"
if [ -s "$SENT" ] && grep -F -q -f "$SENT" "$LOG"; then
  echo "FAIL: $SERVICE's log holds a token the suite sent (ADR 0007, item 12)" >&2
  status=1
else
  echo "ok: $SERVICE's log holds none of the $(wc -l < "$SENT") tokens the suite sent"
fi
exit "$status"
