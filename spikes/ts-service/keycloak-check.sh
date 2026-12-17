#!/bin/sh
# The spike against real Keycloak tokens: the database, the migrations,
# Keycloak and its realm, then the service and keycloak_check.py. Its own
# Compose project, removed afterward. Needs only Docker.
#   spikes/ts-service/keycloak-check.sh
set -eu
cd "$(dirname "$0")"
ROOT="$(cd ../.. && pwd)"
RUN_ID="kc-ts-spike-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
ENV_FILE="$(mktemp)"
compose() {
  docker compose --project-directory "$ROOT" -f "$ROOT/compose.yaml" -f "$ROOT/spikes/ts-service/keycloak.yaml" \
    -p "$RUN_ID" --env-file "$ENV_FILE" "$@"
}
# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() {
  compose --profile tools --profile deploy down --volumes --remove-orphans --rmi local >/dev/null 2>&1 || true
  rm -f "$ENV_FILE"
  rm -rf "${ENV_FILE:?}.d"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

../../tools/stack.sh env "$ENV_FILE"
compose --profile deploy build -q migrate keycloak-owner keycloak keycloak-config ts-service
compose up -d --quiet-pull --wait db
compose run --rm -T migrate >/dev/null
compose --profile deploy run --rm -T keycloak-owner >/dev/null
compose up -d --wait keycloak
compose --profile deploy run --rm -T keycloak-config >/dev/null
compose up -d ts-service
status=0
compose --profile tools run --rm -T kc-check || status=$?
compose logs --no-color ts-service | grep -v '"refused a request"' | tail -3
exit "$status"
