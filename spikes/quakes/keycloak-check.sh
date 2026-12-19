#!/bin/sh
# The spike against real Keycloak tokens: the database, the migrations,
# Keycloak and its realm, the spike's schema, then the service and
# keycloak_check.py. Its own Compose project, removed afterward.
#   spikes/quakes/keycloak-check.sh
set -eu
cd "$(dirname "$0")"
ROOT="$(cd ../.. && pwd)"
RUN_ID="kc-quakes-spike-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
ENV_FILE="$(mktemp)"
c() {
  docker compose --project-directory "$ROOT" -f "$ROOT/compose.yaml" -f "$ROOT/spikes/quakes/keycloak.yaml" \
    -p "$RUN_ID" --env-file "$ENV_FILE" "$@"
}
# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() {
  c --profile tools --profile deploy down --volumes --remove-orphans --rmi local >/dev/null 2>&1 || true
  rm -f "$ENV_FILE"
  rm -rf "${ENV_FILE:?}.d"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

../../tools/stack.sh env "$ENV_FILE"
c --profile deploy --profile tools build -q migrate keycloak-owner keycloak keycloak-config quakes-setup quakes
c up -d --quiet-pull --wait db
c run --rm -T migrate >/dev/null
c --profile deploy run --rm -T keycloak-owner >/dev/null
c up -d --wait keycloak
c --profile deploy run --rm -T keycloak-config >/dev/null
c --profile tools run --rm -T quakes-setup
c up -d quakes
status=0
c --profile tools run --rm -T kc-check || status=$?
c logs --no-color quakes | grep '"refused a request"' | tail -4
exit "$status"
