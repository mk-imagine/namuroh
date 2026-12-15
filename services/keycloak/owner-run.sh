#!/bin/bash
# Keycloak's owner run (ADR 0004): signs in as the schema's owner, lets
# Keycloak's Liquibase create the schema, or change it after an upgrade, and
# stops once Keycloak is ready. A deploy step, run while the runtime Keycloak
# is stopped; the owner's password never reaches the running service.
# Takes the same KC_DB_* settings as Keycloak, with KC_DB_USERNAME the owner,
# and the bootstrap admin's KC_BOOTSTRAP_ADMIN_USERNAME and _PASSWORD.
#
# Once ready, it also sets the master realm's frontendUrl to the admin
# console's address (#141), before keycloak-config signs in. Changing that
# URL changes the master realm's token issuer, so a sign-in held across the
# change gets 401 at its next call: keycloak-config, setting it itself
# (realm/*/master.json), would fail on every fresh Keycloak. Setting it here
# makes keycloak-config's own setting a no-op. realm_drift.py checks the two
# URLs match.
#
# Keycloak checks for missing indexes in the background once it starts, and
# with migration-strategy=update it may create them too, online, on a
# database that reports itself as Enterprise. Indexes change only through the
# migrations or Keycloak's own Liquibase (ADR 0004, #142), so the run turns
# that off. The run stops Keycloak under the check, which then logs "Unable
# to check for missing database indexes": expected and harmless. The runtime
# Keycloak's own check is the one that counts (deploy/README.md).
set -euo pipefail
timeout="${OWNER_RUN_TIMEOUT:-600}"

/opt/keycloak/bin/kc.sh start --optimized \
  --spi-connections-jpa--quarkus--migration-strategy=update \
  --spi-connections-jpa--quarkus--auto-create-missing-indexes=false \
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
    echo "owner run: the schema is current"
    cfg="$(mktemp)"
    KC_CLI_PASSWORD="$KC_BOOTSTRAP_ADMIN_PASSWORD" /opt/keycloak/bin/kcadm.sh config credentials \
      --config "$cfg" --server http://127.0.0.1:8080 --realm master --user "$KC_BOOTSTRAP_ADMIN_USERNAME"
    /opt/keycloak/bin/kcadm.sh update realms/master --config "$cfg" \
      -s attributes.frontendUrl=http://localhost:8081
    rm -f "$cfg"
    echo "owner run: the master realm's frontendUrl is the admin console's address; stopping"
    kill -TERM "$kc"
    wait "$kc" || true
    trap - EXIT
    exit 0
  fi
  sleep 1
done
echo "owner run: not ready after ${timeout}s" >&2
exit 1
