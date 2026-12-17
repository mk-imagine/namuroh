#!/bin/sh
# The spike (#194): the local stack from empty, with the app's server added
# and the front door's Caddyfile swapped for the spike's (compose.yaml here),
# then test_spa.py in tools/browser's image, inside the stack's network, and
# the sign-in rate limit, to show the new routing keeps it. Needs only Docker.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
RUN_ID="spa-spike-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
ENV_FILE="$(mktemp)"
compose() { docker compose --project-directory "$ROOT" -f "$ROOT/compose.yaml" -f "$HERE/compose.yaml" -p "$RUN_ID" --env-file "$ENV_FILE" "$@"; }
# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() {
  [ -n "${KEEP:-}" ] && return
  compose --profile deploy down --volumes --remove-orphans --rmi local >/dev/null 2>&1 || true
  docker rmi -f "$RUN_ID" >/dev/null 2>&1 || true
  rm -f "$ENV_FILE"
  rm -rf "${ENV_FILE:?}.d"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

"$ROOT/tools/stack.sh" env "$ENV_FILE"
set -a
# shellcheck source=/dev/null # a temporary file tools/stack.sh writes
. "$ENV_FILE"
set +a
docker build -q -t "$RUN_ID" "$ROOT/tools/browser" >/dev/null
compose --profile deploy build -q
compose up -d --quiet-pull --wait db
compose run --rm -T migrate >/dev/null
compose --profile deploy run --rm -T keycloak-owner >/dev/null 2>&1
compose up -d --wait keycloak
compose --profile deploy run --rm -T keycloak-config >/dev/null 2>&1
compose up -d whoami
compose up -d --wait app proxy
compose --profile deploy run --rm -T proxy-ca >/dev/null
compose up -d --wait redis gateway

status=0
docker run --rm --network "${RUN_ID}_default" -v "$HERE/test_spa.py:/spike/test_spa.py:ro" \
  -e SITE=https://namuroh.test -e KEYCLOAK=https://auth.namuroh.test -e KC_LOCAL_TEST_PASSWORD \
  "$RUN_ID" -v --rootdir /spike /spike/test_spa.py || status=$?

# The sign-in limit still holds behind the new routing: past 20 a minute
# per address, /login gets 429 (ADR 0017). A minute first, so the browser's
# sign-ins have left the window.
sleep 61
codes=$(docker run --rm --network "${RUN_ID}_default" --entrypoint sh "$RUN_ID" -c \
  'for i in $(seq 25); do curl -sk -o /dev/null -w "%{http_code}\n" https://namuroh.test/login; done')
limited=$(printf '%s\n' "$codes" | grep -c '^429$' || true)
echo "rate limit: $(( 25 - limited )) of 25 sign-in requests let through, $limited refused with 429"
[ "$limited" -ge 1 ] && [ "$limited" -le 24 ] || { echo "FAIL: /login isn't limited" >&2; status=1; }
exit "$status"
