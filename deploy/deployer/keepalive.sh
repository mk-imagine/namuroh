#!/bin/bash
# Production's keep-alive (ADR 0001, #90), daily on production's VM
# (namuroh-keepalive.timer), as root, with the deployer's settings. Always
# Free stops a database after 7 days without activity; this signs in as
# `keepalive`, a user that can only sign in, and runs one query. One run:
#   1. finds the release's migrate image, which carries python-oracledb, as
#      the restore drill does;
#   2. reads keepalive's password from Vault (db-keepalive);
#   3. runs keepalive.py in that image, which signs in and runs
#      `select 1 from dual`, retrying for a few minutes when the database
#      refuses or drops the connection (ADR 0010);
#   4. posts keepalive_ok, 1 or 0, for the alarm "the keep-alive failed"
#      (infra/alerts.tf), and on a pass records its time for the hourly
#      check's keepalive_age_hours (backup-age.sh).
# OCI_CLI replaces Oracle's CLI, and KEEPALIVE_WORK_BASE the work folder's
# parent, for tests (keepalive-test.sh).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
ENV_FILE="${DEPLOYER_ENV:-/etc/namuroh/deployer.env}"
[ -r "$ENV_FILE" ] || { echo "keepalive: no settings at $ENV_FILE" >&2; exit 2; }
set -a
# shellcheck disable=SC1090 # the settings file is the VM's
. "$ENV_FILE"
set +a
: "${STATE_DIR:?}" "${SETTINGS_FILE:?}" "${VAULT_ID:?}" "${OCI_REGION:?}" "${COMPARTMENT_ID:?}"
OCI_CLI_IMAGE="$(sed -n 's/^OCI_CLI_IMAGE="\(.*\)"$/\1/p' "$HERE/deployer.sh")"
SECRET=db-keepalive

say() { echo "keepalive: $*"; }
die() { echo "keepalive: $*" >&2; exit 1; }
oci() {
  if [ -n "${OCI_CLI:-}" ]; then "$OCI_CLI" "$@" --auth instance_principal --region "$OCI_REGION"
  else docker run --rm -i --network host "$OCI_CLI_IMAGE" "$@" --auth instance_principal --region "$OCI_REGION"; fi
}
post() {
  local out
  out="$(oci monitoring metric-data post \
    --endpoint "https://telemetry-ingestion.$OCI_REGION.oraclecloud.com" \
    --metric-data "[{\"namespace\": \"namuroh\", \"compartmentId\": \"$COMPARTMENT_ID\", \"name\": \"keepalive_ok\", \"dimensions\": {\"source\": \"keepalive\"}, \"datapoints\": [{\"timestamp\": \"$(date -u +%Y-%m-%dT%H:%M:%SZ)\", \"value\": $1}]}]")" ||
    echo "keepalive: couldn't post keepalive_ok $1: $out" >&2
}

exec 8>"$STATE_DIR/keepalive.lock"
flock -n 8 || die "another keep-alive is running"

# In memory, root's alone: the password stays here for the run.
work="$(mktemp -d "${KEEPALIVE_WORK_BASE:-/run}/namuroh-keepalive.XXXXXX")"
chmod 700 "$work"
result=0
finish() {
  local code=$?
  rm -rf "$work"
  if [ "$code" -eq 0 ] && [ "$result" -eq 1 ]; then
    date -u +%s > "$STATE_DIR/keepalive-passed"
    post 1
    say "passed"
  else
    post 0
    say "FAILED"
    code=1
  fi
  exit "$code"
}
trap finish EXIT

record="$(cat "$STATE_DIR/current" 2>/dev/null)" || die "no release deployed yet"
images="$STATE_DIR/records/${record##*@sha256:}/deploying"
image_migrate="$(sed -n 's/^migrate //p' "$images" 2>/dev/null)" || true
[ -n "$image_migrate" ] || die "no migrate image in $images"
docker image inspect "$image_migrate" >/dev/null || die "the release's migrate image isn't on this VM"

dsn="$(sed -n 's/^DB_DSN=//p' "$SETTINGS_FILE" | tail -1)"
[ -n "$dsn" ] || die "no DB_DSN in $SETTINGS_FILE"

( umask 077
  oci secrets secret-bundle get-secret-bundle-by-name --vault-id "$VAULT_ID" --secret-name "$SECRET" \
    --query 'data."secret-bundle-content".content' --raw-output | base64 -d > "$work/password"
) || die "can't read $SECRET from Vault"
[ -s "$work/password" ] || die "$SECRET is empty"

say "signing in as keepalive, with $record's migrate image"
docker run --rm -i --network host -e DB_DSN="$dsn" -v "$HERE/keepalive.py:/keepalive/keepalive.py:ro" \
  --entrypoint python "$image_migrate" -I /keepalive/keepalive.py < "$work/password" ||
  die "the database didn't answer the keep-alive"
result=1
