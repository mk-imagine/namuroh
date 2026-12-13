#!/bin/bash
# Keycloak's owner run (ADR 0004): signs in as the schema's owner, lets
# Keycloak's Liquibase create the schema, or change it after an upgrade, and
# stops once Keycloak is ready. A deploy step, run while the runtime Keycloak
# is stopped; the owner's password never reaches the running service.
# Takes the same KC_DB_* settings as Keycloak, with KC_DB_USERNAME the owner.
set -euo pipefail
timeout="${OWNER_RUN_TIMEOUT:-600}"

/opt/keycloak/bin/kc.sh start --optimized \
  --spi-connections-jpa--quarkus--migration-strategy=update \
  --http-enabled=true --hostname-strict=false &
kc=$!
trap 'kill "$kc" 2>/dev/null || true' EXIT

ready() {
  exec 3<>/dev/tcp/127.0.0.1/9000 || return 1
  printf 'GET /health/ready HTTP/1.0\r\nHost: localhost\r\n\r\n' >&3
  local status
  read -r status <&3 || return 1
  exec 3<&-
  [[ $status == *" 200 "* ]]
}

for ((i = 0; i < timeout; i++)); do
  if ! kill -0 "$kc" 2>/dev/null; then
    echo "owner run: Keycloak exited before it was ready" >&2
    wait "$kc" || true
    exit 1
  fi
  if ready 2>/dev/null; then
    echo "owner run: the schema is current; stopping"
    kill -TERM "$kc"
    wait "$kc" || true
    trap - EXIT
    exit 0
  fi
  sleep 1
done
echo "owner run: not ready after ${timeout}s" >&2
exit 1
