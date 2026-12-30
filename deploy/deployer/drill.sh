#!/bin/bash
# The restore drill (ADR 0009, the drill, scripted; #51), monthly on
# production's VM (namuroh-drill.timer), as root, with the deployer's
# settings. One run:
#   1. deletes any database an earlier run left in namuroh-drill;
#   2. creates namuroh-drill there: Always Free, Transaction Processing,
#      production's version, TLS without mTLS, admitting only this VM, with
#      an ADMIN password made for the run and never stored;
#   3. restores the newest nightly backup into it as ADR 0009 says, the
#      admin folder first with the release's runner, then the import, with
#      exactly the dump password's version that dump names (#169), or for
#      a dump made before dumps named one, the current version; checks the
#      copy, and that a full migration run then finds nothing to apply
#      (drill.py fetch and restore, in the release's migrate image);
#   4. runs the release's Keycloak on the copy, as its runtime user, validate
#      only, on a Docker network of its own, and signs the realm's `drill`
#      user in through it (drill.py keycloak);
#   5. removes its work folder, with the secrets it read, then deletes the
#      database, whether the checks passed or not; a run killed outright,
#      which runs no cleanup, leaves its folder in the unit's runtime
#      folder, which systemd removes however the run ends;
#   6. posts drill_ok, 1 or 0, and on a pass records its time for the
#      hourly check's drill_age_days (backup-age.sh), in DATA_STATE_DIR, on
#      the data volume, so it outlives the VM (#165); and records the
#      result itself, 1 or 0, in DATA_STATE_DIR/drill-result, which the
#      hourly check posts as drill_last_ok, so a failure keeps alerting
#      until a drill passes.
# The VM may manage Autonomous Databases in namuroh-drill only, whose quota
# allows one Always Free database and nothing paid (infra/drill.tf).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
ENV_FILE="${DEPLOYER_ENV:-/etc/namuroh/deployer.env}"
[ -r "$ENV_FILE" ] || { echo "drill: no settings at $ENV_FILE" >&2; exit 2; }
set -a
# shellcheck disable=SC1090 # the settings file is the VM's
. "$ENV_FILE"
set +a
: "${STATE_DIR:?}" "${SETTINGS_FILE:?}" "${VAULT_ID:?}" "${OCI_REGION:?}" "${COMPARTMENT_ID:?}"
: "${DRILL_COMPARTMENT_ID:?set DRILL_COMPARTMENT_ID with install-deployer.sh, from the stack output drill_compartment_id}"
: "${PUBLIC_IP:?set PUBLIC_IP with install-deployer.sh, from the stack output public_ip}"
: "${DATA_STATE_DIR:?set DATA_STATE_DIR with install-deployer.sh}"
OCI_CLI_IMAGE="$(sed -n 's/^OCI_CLI_IMAGE="\(.*\)"$/\1/p' "$HERE/deployer.sh")"
# Production's version (infra/database.tf; test.sh checks they agree).
DB_VERSION="26ai"
DB_NAME="namurohdrill"
NETWORK="namuroh-drill"
KEYCLOAK="namuroh-drill-keycloak"

say() { echo "drill: $*"; }
die() { echo "drill: $*" >&2; exit 1; }
setting() { sed -n "s/^$1=//p" "$SETTINGS_FILE" | tail -1; }
# Oracle's CLI prints its own errors (a usage error, for one) on stdout, so
# a call whose output is discarded keeps it and shows it when it fails.
# OCI_CLI replaces it, and DRILL_WORK_BASE the work folder's parent outside
# systemd, for tests (drill-test.sh).
oci() {
  if [ -n "${OCI_CLI:-}" ]; then "$OCI_CLI" "$@" --auth instance_principal --region "$OCI_REGION"
  else docker run --rm -i --network host "$OCI_CLI_IMAGE" "$@" --auth instance_principal --region "$OCI_REGION"; fi
}

exec 8>"$STATE_DIR/drill.lock"
flock -n 8 || die "another drill is running"

# The work folder, root's alone (0700, fresh), with every secret the run
# reads: in the unit's runtime folder, /run/namuroh-drill, which systemd
# makes root's alone and removes when the run ends, however it ends, a kill
# that runs no trap included (RuntimeDirectory=, namuroh-drill.service);
# outside systemd, in /run.
work="$(mktemp -d "${RUNTIME_DIRECTORY:-${DRILL_WORK_BASE:-/run}}/namuroh-drill.XXXXXX")"
# No container can change what root reads or writes here (ADR 0013's way,
# as the deployer hands secrets over):
# - secrets/ is root's alone: what the run reads from Vault and makes. No
#   container mounts it, or the work folder; each gets only the files it
#   reads, each alone and read-only (checks, below).
# - out/ is the migrate image's user's (10001): the one folder a container
#   writes, for the checks' results. Root reads one file there, the dump's
#   label, never through a link (drill.py label), and nothing else.
mkdir -m 700 "$work/secrets" "$work/out"
result=0
post() {
  local out
  out="$(oci monitoring metric-data post \
    --endpoint "https://telemetry-ingestion.$OCI_REGION.oraclecloud.com" \
    --metric-data "[{\"namespace\": \"namuroh\", \"compartmentId\": \"$COMPARTMENT_ID\", \"name\": \"drill_ok\", \"dimensions\": {\"source\": \"drill\"}, \"datapoints\": [{\"timestamp\": \"$(date -u +%Y-%m-%dT%H:%M:%SZ)\", \"value\": $1}]}]")" ||
    echo "drill: couldn't post drill_ok $1: $out" >&2
}

# Every database in namuroh-drill not already gone, by OCID.
drill_databases() {
  oci db autonomous-database list --compartment-id "$DRILL_COMPARTMENT_ID" --all |
    python3 -I -c 'import json, sys
t = sys.stdin.read().strip()
for d in (json.loads(t)["data"] if t else []):
    if d["lifecycle-state"] not in ("TERMINATED", "TERMINATING"):
        print(d["id"])'
}
# A delete waits on its work request, whose states are ACCEPTED, IN_PROGRESS,
# FAILED and SUCCEEDED; the database's own TERMINATED isn't one, and the CLI
# refuses it. Waiting for either end, it prints the state it reached.
delete_databases() {
  local id state
  for id in $(drill_databases); do
    say "deleting $id"
    state="$(oci db autonomous-database delete --autonomous-database-id "$id" --force \
      --wait-for-state SUCCEEDED --wait-for-state FAILED --max-wait-seconds 1800 \
      --query data.status --raw-output)" || true
    [ "$state" = SUCCEEDED ] || echo "drill: couldn't delete $id: $state" >&2
  done
}
# What's still in namuroh-drill after delete_databases. Anything there takes
# the one Always Free slot its quota allows, so the next drill can't create
# its database: a run that leaves one fails, and so alerts the same day.
leftovers() { drill_databases || echo "unknown: the listing failed"; }

finish() {
  local code=$?
  # The work folder first, with every secret the run read from Vault: what
  # follows can wait up to 30 minutes on a database's delete, and systemd
  # stops a run (at TimeoutStartSec, or by hand) with SIGTERM, which runs
  # this, then SIGKILL after TimeoutStopSec (90 s by default), which ends it
  # wherever it is.
  rm -rf "$work"
  docker rm -f "$KEYCLOAK" >/dev/null 2>&1 || true
  docker network rm "$NETWORK" >/dev/null 2>&1 || true
  delete_databases
  left="$(leftovers)"
  if [ -n "$left" ]; then
    echo "drill: still in namuroh-drill after the cleanup, so the next drill can't create its database: $left" >&2
    result=0
  fi
  if [ "$code" -eq 0 ] && [ "$result" -eq 1 ]; then
    post 1
    # By rename, so the hourly check never reads half a time.
    if date -u +%s > "$DATA_STATE_DIR/drill-passed.new" && mv -f "$DATA_STATE_DIR/drill-passed.new" "$DATA_STATE_DIR/drill-passed"; then
      say "passed"
    else
      echo "drill: passed, but couldn't record it in $DATA_STATE_DIR/drill-passed, so its age will alarm" >&2
      code=1
    fi
  else
    post 0
    say "FAILED"
    code=1
  fi
  # The result, for the hourly check to post every hour until the next run
  # (backup-age.sh): drill_ok above is posted once, so its alarm would clear
  # itself an hour later. By rename, so the check never reads half of it;
  # nowhere when the data volume isn't mounted, as the age then alarms.
  if [ -d "$DATA_STATE_DIR" ]; then
    if [ "$code" -eq 0 ]; then echo 1; else echo 0; fi > "$DATA_STATE_DIR/drill-result.new" &&
      mv -f "$DATA_STATE_DIR/drill-result.new" "$DATA_STATE_DIR/drill-result" ||
      echo "drill: couldn't record the result in $DATA_STATE_DIR/drill-result" >&2
  fi
  exit "$code"
}
trap finish EXIT

# Where a pass is recorded: on the data volume, which install-deployer.sh
# checks is mounted before it makes the folder. The folder missing means
# the volume isn't mounted (its fstab entry is nofail), so the run fails
# now, rather than pass with nowhere to record it, or record it on the boot
# volume, where the next rebuild loses it.
[ -d "$DATA_STATE_DIR" ] || die "no $DATA_STATE_DIR, where a pass is recorded: is the data volume mounted at /data?"

# First, so a slot an earlier run left taken fails the run at once.
say "deleting what an earlier run left"
delete_databases
left="$(leftovers)"
[ -z "$left" ] || die "namuroh-drill still holds what an earlier run left, so there's no slot to create in: $left"

say "the release's images"
record="$(cat "$STATE_DIR/current" 2>/dev/null)" || die "no release deployed yet"
images="$STATE_DIR/records/${record##*@sha256:}/deploying"
image_migrate="$(sed -n 's/^migrate //p' "$images")"
image_keycloak="$(sed -n 's/^keycloak //p' "$images")"
[ -n "$image_migrate" ] && [ -n "$image_keycloak" ] || die "no migrate or keycloak image in $images"
docker image inspect "$image_migrate" "$image_keycloak" >/dev/null || die "the release's images aren't on this VM"
say "running $record"

say "secrets, from Vault"
# NAME FILE [VERSION]: the secret's current version, or VERSION, to FILE,
# and its version number to FILE.version, from one read (drill.py secret).
read_secret() {
  oci secrets secret-bundle get-secret-bundle-by-name --vault-id "$VAULT_ID" --secret-name "$1" \
    ${3:+--version-number "$3"} | python3 -I "$HERE/drill.py" secret "$2"
}
# The owners' and runtime users' passwords are the admin folder's, as the
# deployer's migrate service gets them; the dump password with its version,
# which the runner stores for the copy's job, as the deployer's does.
for s in db-backup-dump db-svc-whoami-owner db-svc-whoami-runtime db-svc-keycloak-owner \
  db-svc-keycloak-runtime db-svc-pages-owner db-svc-pages-runtime db-svc-quakes-owner db-svc-quakes-runtime \
  db-svc-lottery-owner db-svc-lottery-runtime db-keepalive keycloak-bootstrap-admin; do
  read_secret "$s" "$work/secrets/$s" || die "can't read $s"
done
# Upper, lower and a digit, 12 to 30 characters, no quote (Autonomous
# Database's rule for ADMIN).
python3 -I -c 'import secrets; print("Dr1" + secrets.token_hex(12))' > "$work/secrets/drill-admin"

say "the production Keycloak's signing keys"
auth_host="$(setting AUTH_HOST)"
curl -fsS --max-time 30 --resolve "$auth_host:443:127.0.0.1" \
  "https://$auth_host/realms/namuroh/protocol/openid-connect/certs" > "$work/production-certs.json" ||
  die "can't read production's signing keys"

say "creating $DB_NAME ($DB_VERSION, Always Free) in namuroh-drill"
python3 -I - "$DRILL_COMPARTMENT_ID" "$DB_NAME" "$DB_VERSION" "$PUBLIC_IP" "$work/secrets/drill-admin" <<'PY' |
import json, sys
c, name, version, ip, pw = sys.argv[1:]
print(json.dumps({"compartmentId": c, "dbName": name, "displayName": "namuroh-drill",
                  "isFreeTier": True, "dbWorkload": "OLTP", "dbVersion": version,
                  "computeModel": "ECPU", "computeCount": 2, "dataStorageSizeInTBs": 1,
                  "isMtlsConnectionRequired": False, "whitelistedIps": [ip],
                  "adminPassword": open(pw).read().strip()}))
PY
  oci db autonomous-database create --from-json file:///dev/stdin \
    --wait-for-state AVAILABLE --max-wait-seconds 1800 > "$work/db.json" ||
  die "couldn't create the drill's database"

# Its TLS descriptor for the consumer group production's DB_DSN names.
group="$(setting DB_DSN | tr '[:upper:]' '[:lower:]' | sed -n 's/.*service_name *= *[a-z0-9]*_\([a-z]*\)\.adb\..*/\1/p')"
dsn="$(python3 -I - "$work/db.json" "${group:-low}" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))["data"]
for p in d["connection-strings"]["profiles"]:
    if (p["consumer-group"].lower() == sys.argv[2] and p["tls-authentication"] == "SERVER"
            and p["protocol"] == "TCPS" and p["host-format"] == "FQDN" and p["syntax-format"] == "LONG"):
        print(p["value"]); break
PY
)"
[ -n "$dsn" ] || die "the drill's database has no TLS descriptor for ${group:-low}"
bucket="$(setting BACKUP_BUCKET_URI)"
printf 'DSN=%s\nBUCKET_URI=%s\nKEYCLOAK_URL=http://%s:8080\nKEYCLOAK_HEALTH=http://%s:9000/health/ready\n' \
  "$dsn" "$bucket" "$KEYCLOAK" "$KEYCLOAK" > "$work/drill.env"
# The migrate image runs as its own user, 10001: out/, still empty, is
# its alone.
chown 10001 "$work/out"

# NETWORK STEP: drill.py STEP, in the release's migrate image, given only
# the files STEP reads (drill.py inputs), each root's and 0444, as the
# deployer's secrets are, each mounted alone and read-only; and out/.
checks() {
  local files f mounts=()
  files="$(python3 -I "$HERE/drill.py" inputs "$2")" || die "drill.py names no inputs for $2"
  for f in $files; do
    chmod 444 "$work/$f"
    mounts+=(-v "$work/$f:/work/$f:ro")
  done
  docker run --rm --network "$1" "${mounts[@]}" -v "$work/out:/work/out" \
    -v "$HERE/drill.py:/drill/drill.py:ro" --entrypoint python "$image_migrate" -I /drill/drill.py "$2" /work
}

say "the admin folder, and the newest nightly backup"
checks host fetch || die "the fetch's checks failed"

# The dump's own password version (#169), read from Vault by its number; a
# dump made before dumps named theirs gets the current one, and a wrong one
# fails the import with ORA-39176.
version="$(python3 -I "$HERE/drill.py" label "$work")" || die "can't read the dump's version from $work/out/dump.json"
current="$(cat "$work/secrets/db-backup-dump.version")"
if [ -n "$version" ]; then
  say "the dump names the dump password's version $version (current: $current); reading that one from Vault"
  read_secret db-backup-dump "$work/secrets/dump-password" "$version" || die "can't read db-backup-dump's version $version"
else
  say "the dump names no password version: made before dumps named theirs (#169), so trying the current one, $current"
  cp "$work/secrets/db-backup-dump" "$work/secrets/dump-password"
fi

say "restoring and checking the copy"
checks host restore || die "the restore's checks failed"

say "Keycloak on the copy"
docker network create "$NETWORK" >/dev/null
# Its database password as production's Keycloak gets it: root's file, 0444,
# alone and read-only.
chmod 444 "$work/secrets/db-svc-keycloak-runtime"
docker run -d --name "$KEYCLOAK" --network "$NETWORK" \
  -v "$work/secrets/db-svc-keycloak-runtime:/run/secrets/db-svc-keycloak-runtime:ro" \
  -e KC_DB_URL="jdbc:oracle:thin:@$dsn" -e KC_DB_SCHEMA=SVC_KEYCLOAK \
  -e KC_DB_USERNAME=svc_keycloak_app -e KC_DB_PASSWORD_FILE=/run/secrets/db-svc-keycloak-runtime \
  -e KC_HTTP_ENABLED=true -e KC_HOSTNAME="http://$KEYCLOAK:8080" \
  "$image_keycloak" start --optimized --spi-connections-jpa--quarkus--migration-strategy=validate >/dev/null
if ! checks "$NETWORK" keycloak; then
  docker logs --tail 50 "$KEYCLOAK" >&2 || true
  die "the sign-in checks failed"
fi
result=1
