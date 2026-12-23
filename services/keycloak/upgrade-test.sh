#!/bin/sh
# Keycloak's upgrade test (ADR 0004, #72), for a PR that changes Keycloak's
# image. It runs the upgrade as a deploy would, from an empty database:
#   1. the old Keycloak (the base branch's services/keycloak/) runs its owner
#      run, then starts as its runtime user, and its realm file is applied;
#   2. the new Keycloak's owner run upgrades that schema;
#   3. the new Keycloak starts as its runtime user, the current realm file is
#      applied over the old realm, and check.py checks sign-in, the claims,
#      whoami, sessions and rights.
# When the image is unchanged from the base, there's no upgrade to test.
#
#   services/keycloak/upgrade-test.sh [BASE_REF]    default origin/main
#   OLD_DIR=dir services/keycloak/upgrade-test.sh   the old Keycloak from a folder
#
# Its own Compose project, removed afterward. Needs Docker and git.
set -eu
cd "$(dirname "$0")"
ROOT="$(cd ../.. && pwd)"
BASE="${1:-origin/main}"
RUN_ID="keycloak-upgrade-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
WORK="$(mktemp -d)"
ENV_FILE="$WORK/env"
LOG="$WORK/log"
from_line() { grep -m1 '^FROM quay.io/keycloak/keycloak:' "$1"; }
tag_of() { from_line "$1" | cut -d@ -f1 | cut -d: -f2; }
# The release a tag names: 26.8.4 of quay.io's rebuild 26.8.4-1, which runs
# and logs as Keycloak 26.8.4 (tools/keycloak-driver).
release_of() { printf '%s\n' "${1%-*}"; }
# The version a Keycloak container says it runs, from its startup line.
ran() { compose logs --no-color "$1" | grep -o 'Keycloak [0-9][0-9.]* on JVM' | tail -1 | cut -d' ' -f2; }

if [ -n "${OLD_DIR:-}" ]; then
  old="$OLD_DIR"
else
  old="$WORK/old"
  mkdir -p "$old"
  git -C "$ROOT" archive "$BASE" services/keycloak | tar -x -C "$WORK"
  mv "$WORK/services/keycloak"/* "$old"/
fi
if [ "$(from_line "$old/Dockerfile")" = "$(from_line Dockerfile)" ]; then
  echo "Keycloak's image is the same as the old one's; there's no upgrade to test."
  rm -rf "$WORK"
  exit 0
fi
old_tag="$(tag_of "$old/Dockerfile")"
new_tag="$(tag_of Dockerfile)"
echo "upgrade: $old_tag -> $new_tag"

compose() { docker compose --project-directory "$ROOT" -f "$ROOT/compose.yaml" -p "$RUN_ID" --env-file "$ENV_FILE" "$@"; }
# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() {
  compose --profile deploy down --volumes --remove-orphans --rmi local >/dev/null 2>&1 || true
  docker rmi -f "$RUN_ID-keycloak-owner" "$RUN_ID-keycloak" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

../../tools/stack.sh env "$ENV_FILE"
set -a
# shellcheck source=/dev/null # a temporary file tools/stack.sh writes
. "$ENV_FILE"
set +a
compose build -q migrate whoami
compose up -d --quiet-pull --wait db
compose run --rm -T migrate >/dev/null

# 1. The old Keycloak, under the names Compose gives its built images.
docker build -q -t "$RUN_ID-keycloak-owner" -t "$RUN_ID-keycloak" "$old" >/dev/null
start=$(date +%s)
compose --profile deploy run --rm -T keycloak-owner >> "$LOG" 2>&1 || { tail -40 "$LOG"; exit 1; }
compose up -d --no-build --wait keycloak
# The old branch's realm file.
# In a subshell: an assignment before a function call may outlast the call
# (macOS's /bin/sh, bash 3.2, keeps it), and step 3 must apply the new realm (#150).
(REALM_DIR="$old/realm/local"; export REALM_DIR
  compose --profile deploy run --rm -T keycloak-config) >> "$LOG" 2>&1 || { tail -40 "$LOG"; exit 1; }
echo "old Keycloak: schema created and realm applied in $(( $(date +%s) - start )) s"
# The test means nothing unless the old phase really ran the old Keycloak.
[ "$(ran keycloak)" = "$(release_of "$old_tag")" ] || { echo "FAIL: the old phase ran Keycloak $(ran keycloak), not $old_tag" >&2; exit 1; }
compose stop keycloak >/dev/null 2>&1

# 2. The new Keycloak's owner run, on the old schema.
compose --profile deploy build -q keycloak-owner keycloak
start=$(date +%s)
compose --profile deploy run --rm -T keycloak-owner >> "$LOG" 2>&1 || { tail -40 "$LOG"; exit 1; }
echo "new owner run: schema upgraded in $(( $(date +%s) - start )) s"

# 3. The new Keycloak as its runtime user, then the same checks as test.sh.
compose up -d --no-build --wait --force-recreate keycloak
compose --profile deploy run --rm -T keycloak-config >> "$LOG" 2>&1 || { tail -40 "$LOG"; exit 1; }
compose up -d whoami
[ "$(ran keycloak)" = "$(release_of "$new_tag")" ] || { echo "FAIL: the new phase ran Keycloak $(ran keycloak), not $new_tag" >&2; exit 1; }
echo "ran: Keycloak $old_tag, then $new_tag"
status=0
compose run --rm -T --entrypoint python -v "$PWD/check.py:/check.py:ro" \
  -e KC_LOCAL_CHECK_SECRET -e KC_LOCAL_TEST_PASSWORD -e KC_BOOTSTRAP_ADMIN_PASSWORD -e SVC_KEYCLOAK_APP_PASSWORD \
  migrate /check.py || status=$?
compose logs --no-color keycloak > "$WORK/new.log"
missing=$(grep -c 'Missing database index' "$WORK/new.log" || true)
if [ "$missing" -ne 0 ]; then
  echo "FAIL: the upgraded Keycloak reports $missing missing indexes" >&2
  status=1
fi
exit "$status"
