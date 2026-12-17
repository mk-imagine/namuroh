#!/bin/sh
# Runs the conformance suite (#37) against one service, black box:
#   tools/conformance/run.sh whoami [pytest arguments]
# The service runs as it ships, against Oracle Free with the repository's
# migrations applied, and trusts the suite's stand-in issuer
# (services/<name>.yaml). Afterward, the service's log must hold none of the
# tokens the suite sent (ADR 0007, item 12). Its own Compose project, removed
# afterward. Needs only Docker.
set -eu
[ $# -ge 1 ] || { echo "usage: tools/conformance/run.sh SERVICE [pytest arguments]" >&2; exit 2; }
SERVICE="$1"; shift
cd "$(dirname "$0")"
ROOT="$(cd ../.. && pwd)"
[ -f "services/$SERVICE.yaml" ] || { echo "no tools/conformance/services/$SERVICE.yaml" >&2; exit 2; }
RUN_ID="conformance-$SERVICE-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
ENV_FILE="$(mktemp)"
SENT="$(mktemp)"
LOG="$(mktemp)"
compose() {
  docker compose --project-directory "$ROOT" -f "$ROOT/compose.yaml" -f "$ROOT/tools/conformance/services/$SERVICE.yaml" \
    -p "$RUN_ID" --env-file "$ENV_FILE" "$@"
}
# shellcheck disable=SC2329 # run by the EXIT trap; SC2329 misfires when a script ends in exit "$var"
cleanup() {
  compose --profile tools down --volumes --remove-orphans --rmi local >/dev/null 2>&1 || true
  rm -f "$ENV_FILE" "$SENT" "$LOG"
  rm -rf "${ENV_FILE:?}.d"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

../stack.sh env "$ENV_FILE"
compose --profile tools build -q migrate issuer suite "$SERVICE"
compose up -d --quiet-pull --wait db issuer
compose run --rm -T migrate >/dev/null
compose run --rm -T fixtures >/dev/null
compose up -d "$SERVICE"
status=0
compose run --rm -T suite "$@" || status=$?

# Item 12: no token the suite sent may appear in the service's log.
compose run --rm -T --entrypoint cat suite /keys/sent-tokens.txt | sort -u | grep -v '^$' > "$SENT" || true
compose logs --no-color "$SERVICE" > "$LOG"
if [ -s "$SENT" ] && grep -F -q -f "$SENT" "$LOG"; then
  echo "FAIL: $SERVICE's log holds a token the suite sent (ADR 0007, item 12)" >&2
  status=1
else
  echo "ok: $SERVICE's log holds none of the $(wc -l < "$SENT") tokens the suite sent"
fi
exit "$status"
