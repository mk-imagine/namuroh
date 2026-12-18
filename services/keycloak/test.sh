#!/bin/sh
# Keycloak in the local stack (#86), from an empty database, as its own Compose
# project: the migrations, the owner run, Keycloak as its runtime user, and
# whoami. Then check.py: sign-in, ADR 0005's claims, whoami accepting the
# token, the sessions and the runtime user's rights; realm_check.py, the
# realm changing after its first start; lockout_check.py, the realm's
# lockout. Last, it reports the warnings ADR 0004 left open (#21, #25). Removes everything afterward.
# Needs only Docker.
set -eu
cd "$(dirname "$0")"
ROOT="$(cd ../.. && pwd)"
RUN_ID="keycloak-test-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
ENV_FILE="$(mktemp)"
LOG="$(mktemp)"
compose() { docker compose --project-directory "$ROOT" -f "$ROOT/compose.yaml" -p "$RUN_ID" --env-file "$ENV_FILE" "$@"; }
# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() {
  compose --profile deploy down --volumes --remove-orphans --rmi local >/dev/null 2>&1 || true
  rm -f "$ENV_FILE" "$LOG" "$LOG.config"
  rm -rf "${ENV_FILE:?}.d"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

../../tools/stack.sh env "$ENV_FILE"
compose --profile deploy build -q
compose up -d --quiet-pull --wait db
compose run --rm -T migrate >/dev/null
# The deployer's Keycloak rule (ADR 0011, #92): the schema's recorded version,
# none before the owner run and the image's own after it.
kc_version() { compose run --rm -T migrate keycloak-version 2>&1 | tail -1; }
# Compose names a built service's image <project>-<service>.
image_version=$(docker image inspect "$RUN_ID-keycloak-owner" \
  --format '{{index .Config.Labels "org.opencontainers.image.version"}}')
[ "$(kc_version)" = none ] || { echo "FAIL: keycloak-version before the owner run: $(kc_version)" >&2; exit 1; }
start=$(date +%s)
compose --profile deploy run --rm -T keycloak-owner > "$LOG" 2>&1 || { cat "$LOG"; exit 1; }
echo "owner run: $(( $(date +%s) - start )) s"
schema_version=$(kc_version)
[ -n "$image_version" ] && [ "$schema_version" = "$image_version" ] ||
  { echo "FAIL: keycloak-version is '$schema_version' after the owner run; the image says '$image_version'" >&2; exit 1; }
echo "PASS keycloak-version: none before the owner run, $schema_version after, the image's own"
start=$(date +%s)
compose up -d --wait keycloak
echo "Keycloak ready: $(( $(date +%s) - start )) s"
start=$(date +%s)
compose --profile deploy run --rm -T keycloak-config > "$LOG.config" 2>&1 || { tail -40 "$LOG.config"; exit 1; }
echo "realm applied: $(( $(date +%s) - start )) s"
compose up -d whoami

# check.py's secrets, from the stack's env file.
set -a
# shellcheck source=/dev/null # a temporary file tools/stack.sh writes
. "$ENV_FILE"
set +a
status=0
compose run --rm -T --entrypoint python \
  -v "$PWD/check.py:/check.py:ro" \
  -e KC_LOCAL_CHECK_SECRET -e KC_LOCAL_TEST_PASSWORD -e KC_BOOTSTRAP_ADMIN_PASSWORD -e SVC_KEYCLOAK_APP_PASSWORD \
  migrate /check.py || status=$?

# #20: the realm changes after its first start, through keycloak-config-cli.
STATE="$(mktemp -d)"
chmod 777 "$STATE"
realm_check() {
  compose run --rm -T --entrypoint python -v "$PWD/realm_check.py:/realm_check.py:ro" -v "$STATE:/state" \
    -v "$PWD/realm/local/namuroh.json:/realm.json:ro" \
    -e STATE_DIR=/state -e KC_LOCAL_CHECK_SECRET -e KC_LOCAL_TEST_PASSWORD -e KC_BOOTSTRAP_ADMIN_PASSWORD \
    migrate /realm_check.py "$1" || status=$?
}
mkdir -p "$STATE/changed"
python3 - "$PWD/realm/local/namuroh.json" "$STATE/changed/namuroh.json" <<'PY'
import json, sys
r = json.load(open(sys.argv[1]))
r["displayName"] = "namuroh (changed)"
r["groups"].append({"name": "notes", "path": "/notes"})
json.dump(r, open(sys.argv[2], "w"), indent=2)
PY
chmod -R a+rX "$STATE/changed"
realm_check start
# In a subshell: an assignment before a function call may outlast the call
# (macOS's /bin/sh, bash 3.2, keeps it), and the next run must not see it (#150).
(REALM_DIR="$STATE/changed"; export REALM_DIR
  compose --profile deploy run --rm -T keycloak-config) >> "$LOG.config" 2>&1 || { tail -40 "$LOG.config"; exit 1; }
realm_check changed
compose --profile deploy run --rm -T keycloak-config >> "$LOG.config" 2>&1 || { tail -40 "$LOG.config"; exit 1; }
realm_check restored
# #171: a hand edit to a setting the file names doesn't outlast the next run
# of the same file; a key added by hand does.
realm_check console
start=$(date +%s)
compose --profile deploy run --rm -T keycloak-config >> "$LOG.config" 2>&1 || { tail -40 "$LOG.config"; exit 1; }
echo "realm applied again, unchanged: $(( $(date +%s) - start )) s"
realm_check reapplied
rm -rf "$STATE"

# The realm's lockout, temporary and silent (ADR 0017), straight at
# Keycloak: the browser test's sign-ins through Caddy are at their limit (#213).
start=$(date +%s)
lockout_check() {
  compose run --rm -T --entrypoint python -v "$PWD/lockout_check.py:/lockout_check.py:ro" \
    -v "$PWD/realm/local/namuroh.json:/realm.json:ro" \
    -e KC_GATEWAY_REDIRECT_URI="https://${SITE_HOST:-namuroh.test}/callback" \
    -e KC_LOCAL_CHECK_SECRET -e KC_LOCAL_TEST_PASSWORD -e KC_BOOTSTRAP_ADMIN_PASSWORD \
    migrate /lockout_check.py "$@" || status=$?
}
lockout_check
compose restart keycloak >/dev/null 2>&1
compose up -d --wait keycloak
lockout_check restarted
# deploy/README.md's runbook, "Unlocking a locked account", with the
# password given rather than asked for.
# shellcheck disable=SC2016 # expanded by the container's shell
compose exec -T -e KC_BOOTSTRAP_ADMIN_PASSWORD keycloak sh -c '
  kc() { /opt/keycloak/bin/kcadm.sh "$@" --config /tmp/kcadm.config; }
  kc config credentials --server http://localhost:8080 --realm master --user bootstrap-admin \
    --password "$KC_BOOTSTRAP_ADMIN_PASSWORD" &&
  id=$(kc get users -r namuroh -q exact=true -q username=carol --fields id --format csv --noquotes) &&
  kc get attack-detection/brute-force/users/$id -r namuroh &&
  kc delete attack-detection/brute-force/users/$id -r namuroh &&
  rm /tmp/kcadm.config' || { echo "FAIL: kcadm.sh didn't unlock carol" >&2; status=1; }
lockout_check unlocked
echo "lockout checked: $(( $(date +%s) - start )) s"

compose stop keycloak >/dev/null 2>&1
compose run --rm -T --entrypoint python -v "$PWD/check.py:/check.py:ro" -e SVC_KEYCLOAK_APP_PASSWORD \
  migrate /check.py rights || status=$?

compose logs --no-color keycloak >> "$LOG"   # still there after the stop
# #21: with the schema named in capitals, Keycloak finds its indexes; a
# "Missing database index" warning now means a real one.
missing=$(grep -c 'Missing database index' "$LOG" || true)
if [ "$missing" -ne 0 ]; then
  echo "FAIL: Keycloak reports $missing missing indexes" >&2
  status=1
fi
# #25: Liquibase's DBA_RECYCLEBIN warnings, during the owner run only;
# harmless (services/keycloak/README.md).
echo "warnings: $missing missing indexes (#21); $(grep -c 'DBA_RECYCLEBIN' "$LOG" || true) DBA_RECYCLEBIN (#25, harmless)"
if [ -n "${KEEP_LOG:-}" ]; then cp "$LOG" "$KEEP_LOG"; fi
exit "$status"
