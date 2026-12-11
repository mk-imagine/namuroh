#!/bin/sh
# Forces a new user's random ID to collide with alice's, three ways, then runs
# S2's usual checks with the plugin at its defaults. Run from spikes/s2 with
# the local stack up. Exit 0 only if every check passes.
set -u
export COMPOSE_FILE=compose.yaml:compose.uid-retry.yaml
check() { docker compose --profile tools run --rm check "$@"; }
start() { # $1 max attempts, $2 forced IDs
  UID_MAX_ATTEMPTS=$1 UID_TEST_FIRST_IDS=$2 docker compose up -d --wait --force-recreate keycloak >/dev/null 2>&1
}
logs() {
  docker compose logs --no-log-prefix keycloak \
    | grep -E "namuroh user IDs|already taken|No unused user ID|KC-SERVICES0047|ORA-00001|Could not create user" \
    | cut -c25-260
}

start 5 ""
ALICE=$(check alice-id) || exit 1
echo "alice's ID: $ALICE"
failed=0
for spec in "refused 0 1" "retried 5 2" "exhausted 3 3"; do
  set -- $spec
  ids=""; i=0
  while [ $i -lt "$3" ]; do ids="$ids$ALICE,"; i=$((i + 1)); done
  echo; echo "== $1: up to $2 attempts, the first $3 IDs forced to alice's"
  start "$2" "$ids"
  check collide "$1" || failed=1
  logs
done
echo; echo "== defaults (5 attempts, nothing forced): S2's usual checks"
start 5 ""
check all || failed=1
exit $failed
