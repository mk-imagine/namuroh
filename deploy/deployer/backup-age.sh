#!/bin/sh
# The backups' outside check (ADR 0009, #50; ADR 0015): the newest dump's age,
# in hours, posted as the metric backup_age_hours (source backup-check), for
# the alarm "no recent backup" (infra/alerts.tf). It also posts the restore
# drill's and the keep-alive's ages, and Keycloak's index check, below.
# systemd runs it hourly as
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

# The restore drill's age, in days (ADR 0009, #51): since the last passing
# drill (drill.sh writes STATE_DIR/drill-passed), or, before the first, since
# the drill was installed (STATE_DIR/drill-installed), so a drill that never
# passes alerts too.
drill_age=""
if [ -n "${STATE_DIR:-}" ]; then
  since="$(cat "$STATE_DIR/drill-passed" 2>/dev/null || cat "$STATE_DIR/drill-installed" 2>/dev/null || true)"
  case "$since" in
    ''|*[!0-9]*) ;;
    *) drill_age="$(( ($(date -u +%s) - since) / 86400 ))"
       echo "backup-age: the last passing drill was $drill_age days ago" ;;
  esac
fi

# Keycloak's index check (ADR 0004, #142): once the runtime Keycloak starts,
# it compares its schema's indexes with its changelogs, in the background,
# and logs a warning for each one missing, or one that's invalid, or that it
# couldn't check at all. A pass logs nothing, and nothing says when the check
# ended, so this reads the running container's log since its start, every
# hour: any of those warnings posts keycloak_indexes_ok 0, else 1. A check
# still running reads as 1 until the next hour. A 0 sticks for that start
# (STATE_DIR/keycloak-indexes), so the warning rotating out of Docker's log
# never clears it; only a new start, which checks again, does. No running
# Keycloak posts nothing: there's no check to report, and the runtime
# Keycloak is stopped during each deploy's owner run on purpose.
# DOCKER_CLI replaces Docker's CLI, for tests.
dkr() { if [ -n "${DOCKER_CLI:-}" ]; then "$DOCKER_CLI" "$@"; else docker "$@"; fi; }
indexes_ok=""
kc="$(dkr ps -q --filter "label=com.docker.compose.project=${PROJECT:-namuroh}" \
  --filter label=com.docker.compose.service=keycloak 2>/dev/null | head -1)" || kc=""
start=""
if [ -n "$kc" ]; then start="$(dkr inspect --format '{{.State.StartedAt}}' "$kc" 2>/dev/null)" || start=""; fi
if [ -z "$start" ]; then
  echo "backup-age: no running Keycloak, so no index check to report"
else
  sticky="${STATE_DIR:+$STATE_DIR/keycloak-indexes}"
  if [ -n "$sticky" ] && [ "$(cat "$sticky" 2>/dev/null)" = "$kc $start 0" ]; then
    indexes_ok=0
  elif ! dkr logs --since "$start" "$kc" > "$work/keycloak.log" 2>&1; then
    echo "backup-age: can't read Keycloak's log" >&2
    indexes_ok=0
  elif grep -qE 'Missing database index|Invalid database index|Unable to check for missing database indexes' "$work/keycloak.log"; then
    indexes_ok=0
    if [ -n "$sticky" ]; then echo "$kc $start 0" > "$sticky"; fi
  else
    indexes_ok=1
  fi
  if [ "$indexes_ok" = 1 ]; then
    echo "backup-age: Keycloak, started $start, reports no index problem"
  else
    echo "backup-age: Keycloak, started $start, reports an index problem: sudo docker logs $kc 2>&1 | grep -E 'database index'" >&2
  fi
fi

# The keep-alive's age, in hours (ADR 0001, #90): since its last pass
# (keepalive.sh writes STATE_DIR/keepalive-passed), or, before the first,
# since it was installed (STATE_DIR/keepalive-installed). Posted hourly
# here, so its alarm needs no absence alarm of its own for a daily job.
keepalive_age=""
if [ -n "${STATE_DIR:-}" ]; then
  since="$(cat "$STATE_DIR/keepalive-passed" 2>/dev/null || cat "$STATE_DIR/keepalive-installed" 2>/dev/null || true)"
  case "$since" in
    ''|*[!0-9]*) ;;
    *) keepalive_age="$(( ($(date -u +%s) - since) / 3600 ))"
       echo "backup-age: the last passing keep-alive was $keepalive_age hours ago" ;;
  esac
fi

if [ -n "${HEARTBEAT_FILE:-}" ]; then
  echo "backup_age_hours $age" >> "$HEARTBEAT_FILE"
  if [ -n "$drill_age" ]; then echo "drill_age_days $drill_age" >> "$HEARTBEAT_FILE"; fi
  if [ -n "$indexes_ok" ]; then echo "keycloak_indexes_ok $indexes_ok" >> "$HEARTBEAT_FILE"; fi
  if [ -n "$keepalive_age" ]; then echo "keepalive_age_hours $keepalive_age" >> "$HEARTBEAT_FILE"; fi
  exit 0
fi
: "${COMPARTMENT_ID:?set COMPARTMENT_ID}"
now="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
metric() { printf '{"namespace": "namuroh", "compartmentId": "%s", "name": "%s", "dimensions": {"source": "backup-check"}, "datapoints": [{"timestamp": "%s", "value": %s}]}' "$COMPARTMENT_ID" "$1" "$now" "$2"; }
data="$(metric backup_age_hours "$age")"
if [ -n "$drill_age" ]; then data="$data, $(metric drill_age_days "$drill_age")"; fi
if [ -n "$indexes_ok" ]; then data="$data, $(metric keycloak_indexes_ok "$indexes_ok")"; fi
if [ -n "$keepalive_age" ]; then data="$data, $(metric keepalive_age_hours "$keepalive_age")"; fi
oci monitoring metric-data post --auth instance_principal \
  --endpoint "https://telemetry-ingestion.${OCI_REGION:?set OCI_REGION}.oraclecloud.com" \
  --metric-data "[$data]" >/dev/null
