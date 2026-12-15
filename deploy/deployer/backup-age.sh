#!/bin/sh
# The backups' outside check (ADR 0009, #50; ADR 0015): the newest dump's age,
# in hours, posted as the metric backup_age_hours (source backup-check), for
# the alarm "no recent backup" (infra/alerts.tf). systemd runs it hourly as
# root (namuroh-backup-check.timer), beside the deployer, with its settings.
#
# It lists the bucket's nightly/ and monthly/ through the VM's instance
# principal, which may inspect the bucket (names and times) but not read a
# dump. No dump at all posts 9999, so the alarm fires; a listing that fails
# posts nothing, so the alarm for a silent check fires instead.
#
# OCI_CLI replaces Oracle's CLI in Docker, and HEARTBEAT_FILE collects what
# would be posted, for tests (backup-age-test.sh).
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
ENV_FILE="${DEPLOYER_ENV:-/etc/namuroh/deployer.env}"
[ -r "$ENV_FILE" ] || { echo "backup-age: no settings at $ENV_FILE" >&2; exit 2; }
set -a
# shellcheck disable=SC1090 # the settings file is the VM's
. "$ENV_FILE"
set +a
: "${SETTINGS_FILE:?}"
OCI_CLI_IMAGE="$(sed -n 's/^OCI_CLI_IMAGE="\(.*\)"$/\1/p' "$HERE/deployer.sh")"

uri="$(sed -n 's/^BACKUP_BUCKET_URI=//p' "$SETTINGS_FILE" | tail -1)"
ns="$(printf '%s' "$uri" | sed -n 's#^https://objectstorage\.[a-z0-9-]*\.oraclecloud\.com/n/\([a-z0-9]*\)/b/\([A-Za-z0-9._-]*\)/o/$#\1#p')"
bucket="$(printf '%s' "$uri" | sed -n 's#^https://objectstorage\.[a-z0-9-]*\.oraclecloud\.com/n/\([a-z0-9]*\)/b/\([A-Za-z0-9._-]*\)/o/$#\2#p')"
[ -n "$ns" ] && [ -n "$bucket" ] || { echo "backup-age: BACKUP_BUCKET_URI in $SETTINGS_FILE isn't a bucket's URI: '$uri'" >&2; exit 2; }

oci() {
  if [ -n "${OCI_CLI:-}" ]; then "$OCI_CLI" "$@"
  else docker run --rm --network host "$OCI_CLI_IMAGE" "$@"; fi
}
list() {
  oci os object list --auth instance_principal ${OCI_REGION:+--region "$OCI_REGION"} \
    --namespace "$ns" --bucket-name "$bucket" --prefix "$1" --fields timeCreated --all
}

work="$(mktemp -d)"
# shellcheck disable=SC2064 # expand now: the folder to remove is this one
trap "rm -rf '${work:?}'" EXIT
list nightly/ > "$work/nightly.json" || { echo "backup-age: can't list nightly/ in $bucket" >&2; exit 1; }
list monthly/ > "$work/monthly.json" || { echo "backup-age: can't list monthly/ in $bucket" >&2; exit 1; }

age="$(python3 -I - "$work/nightly.json" "$work/monthly.json" <<'PY'
import json, sys
from datetime import datetime, timezone
newest = None
for path in sys.argv[1:]:
    text = open(path).read().strip()
    for o in (json.loads(text).get("data", []) if text else []):
        if o.get("name", "").endswith(".dmp") and o.get("time-created"):
            t = datetime.fromisoformat(o["time-created"].replace("Z", "+00:00"))
            newest = t if newest is None or t > newest else newest
print(9999 if newest is None else round((datetime.now(timezone.utc) - newest).total_seconds() / 3600, 1))
PY
)"
echo "backup-age: the newest backup is $age hours old"

if [ -n "${HEARTBEAT_FILE:-}" ]; then echo "backup_age_hours $age" >> "$HEARTBEAT_FILE"; exit 0; fi
: "${COMPARTMENT_ID:?set COMPARTMENT_ID}"
oci monitoring metric-data post --auth instance_principal \
  --endpoint "https://telemetry-ingestion.${OCI_REGION:?set OCI_REGION}.oraclecloud.com" \
  --metric-data "[{\"namespace\": \"namuroh\", \"compartmentId\": \"$COMPARTMENT_ID\", \"name\": \"backup_age_hours\", \"dimensions\": {\"source\": \"backup-check\"}, \"datapoints\": [{\"timestamp\": \"$(date -u +%Y-%m-%dT%H:%M:%SZ)\", \"value\": $age}]}]" \
  >/dev/null
