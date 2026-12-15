#!/bin/sh
# shellcheck disable=SC2329,SC2016 # helpers run through check; $1 and $2 are the inner shell's
# Tests backup-age.sh with a stand-in for Oracle's CLI, offline: the newest
# dump's age across nightly/ and monthly/, logs ignored; 9999 with no dump;
# nothing posted, and a failure, when the listing fails; a refusal of a
# BACKUP_BUCKET_URI that isn't one; the restore drill's age, in days, and the
# keep-alive's, in hours, each since its last pass or, before one, its
# install; Keycloak's index check, from a stand-in for Docker's CLI (#142).
# Needs python3.
set -eu
cd "$(dirname "$0")"
HERE="$(pwd)"
WORK="$(mktemp -d)"
# shellcheck disable=SC2064 # expand now: the folder to remove is this one
trap "rm -rf '${WORK:?}'" EXIT
failures=0
check() { label="$1"; shift; if "$@"; then echo "PASS: $label"; else echo "FAIL: $label"; failures=$((failures + 1)); fi; }

ago() { python3 -I -c 'import sys; from datetime import datetime, timedelta, timezone
print((datetime.now(timezone.utc) - timedelta(hours=float(sys.argv[1]))).isoformat())' "$1"; }
# listing PREFIX: what the stand-in CLI prints for that prefix.
cat > "$WORK/oci" <<'SH'
#!/bin/sh
prefix=""; while [ $# -gt 0 ]; do [ "$1" = --prefix ] && prefix="$2"; shift; done
f="$LISTINGS/$(echo "$prefix" | tr -d /)"
[ -f "$f.fail" ] && exit 1
cat "$f.json" 2>/dev/null || echo '{"data": []}'
SH
chmod +x "$WORK/oci"
# The stand-in Docker: a running Keycloak when $DOCKERS/id exists, started at
# $DOCKERS/started, with $DOCKERS/log as its log since then.
cat > "$WORK/docker" <<'SH'
#!/bin/sh
case "$1" in
  ps) cat "$DOCKERS/id" 2>/dev/null || true ;;
  inspect) cat "$DOCKERS/started" ;;
  logs) [ -f "$DOCKERS/logs.fail" ] && exit 1; cat "$DOCKERS/log" ;;
  *) exit 2 ;;
esac
SH
chmod +x "$WORK/docker"
settings() {
  printf 'SETTINGS_FILE=%s\nCOMPARTMENT_ID=ocid1.compartment.oc1..x\nOCI_REGION=us-sanjose-1\n' "$WORK/settings.env" > "$WORK/deployer.env"
  printf 'BACKUP_BUCKET_URI=%s\n' "$1" > "$WORK/settings.env"
}
URI=https://objectstorage.us-sanjose-1.oraclecloud.com/n/axabc123/b/namuroh-backups/o/
run() { rm -f "$WORK/beats"; DEPLOYER_ENV="$WORK/deployer.env" OCI_CLI="$WORK/oci" LISTINGS="$WORK/l" \
  DOCKER_CLI="$WORK/docker" DOCKERS="$WORK/d" HEARTBEAT_FILE="$WORK/beats" "$HERE/backup-age.sh" > "$WORK/out" 2>&1; }
posted() { [ "$(cat "$WORK/beats" 2>/dev/null)" = "backup_age_hours $1" ]; }
near() { python3 -I -c 'import sys; v = float(open(sys.argv[1]).read().split()[1]); sys.exit(0 if abs(v - float(sys.argv[2])) < 0.2 else 1)' "$WORK/beats" "$1"; }

mkdir -p "$WORK/l" "$WORK/d"; settings "$URI"
cat > "$WORK/l/nightly.json" <<JSON
{"data": [{"name": "nightly/namuroh-a.dmp", "time-created": "$(ago 50)"},
          {"name": "nightly/namuroh-b.dmp", "time-created": "$(ago 5)"},
          {"name": "nightly/namuroh-c.log", "time-created": "$(ago 1)"}]}
JSON
cat > "$WORK/l/monthly.json" <<JSON
{"data": [{"name": "monthly/namuroh-a.dmp", "time-created": "$(ago 300)"}]}
JSON
run; check "the newest dump across both folders, 5 hours old; a newer log ignored" near 5
rm "$WORK/l/nightly.json"
run; check "only a monthly dump, 300 hours old" near 300
rm "$WORK/l/monthly.json"
run; check "no dump at all: 9999, so the alarm fires" posted 9999
touch "$WORK/l/nightly.fail"
check "a listing that fails: the run fails" sh -c '! DEPLOYER_ENV="$1/deployer.env" OCI_CLI="$1/oci" LISTINGS="$1/l" HEARTBEAT_FILE="$1/beats" "$2/backup-age.sh" >/dev/null 2>&1' sh "$WORK" "$HERE"
rm -f "$WORK/beats"
run || true; check "  ... and posts nothing" test ! -e "$WORK/beats"
rm "$WORK/l/nightly.fail"
# The drill's age, from STATE_DIR.
mkdir -p "$WORK/state"; echo "STATE_DIR=$WORK/state" >> "$WORK/deployer.env"
drill() { grep -qx "drill_age_days $1" "$WORK/beats"; }
run; check "no drill state at all: no drill age posted" sh -c '! grep -q drill_age_days "$1/beats"' sh "$WORK"
echo $(( $(date -u +%s) - 3 * 86400 - 60 )) > "$WORK/state/drill-installed"
run; check "installed 3 days ago, never passed: 3 days" drill 3
echo $(( $(date -u +%s) - 86400 - 60 )) > "$WORK/state/drill-passed"
run; check "passed a day ago: 1 day" drill 1
echo $(( $(date -u +%s) - 40 * 86400 )) > "$WORK/state/drill-passed"
run; check "passed 40 days ago, installed 3 days ago: 40 days, so the alarm fires" drill 40
# Keycloak's index check (#142), with STATE_DIR still set.
indexes() { grep -qx "keycloak_indexes_ok $1" "$WORK/beats"; }
run; check "no running Keycloak: no index result posted" sh -c '! grep -q keycloak_indexes_ok "$1/beats"' sh "$WORK"
check "  ... and the backup's age still posted" grep -q '^backup_age_hours ' "$WORK/beats"
echo 4f2a > "$WORK/d/id"; echo 2026-12-15T10:00:00.1Z > "$WORK/d/started"
printf '%s\n' 'INFO  [io.quarkus] Keycloak 26.8.2 on JVM started' 'INFO  [org.keycloak] Listening on: http://0.0.0.0:8080' > "$WORK/d/log"
run; check "Keycloak's log has no index warning: 1" indexes 1
echo 'WARN  [org.keycloak.quarkus.runtime.storage.database.jpa.DatabaseIndexChecker] (db-index-checker) Missing database index IDX_X on table USER_ENTITY. Create the index manually: CREATE INDEX IDX_X ON USER_ENTITY(EMAIL)' >> "$WORK/d/log"
run; check "a \"Missing database index\" warning: 0" indexes 0
printf '%s\n' 'INFO  [io.quarkus] Keycloak 26.8.2 on JVM started' > "$WORK/d/log"
run; check "  ... still 0 once the warning has rotated out of the log, for the same start" indexes 0
echo 2026-12-15T11:00:00.2Z > "$WORK/d/started"
run; check "  ... and 1 after a new start whose check passed" indexes 1
echo 'WARN  [org.keycloak.quarkus.runtime.storage.database.jpa.DatabaseIndexChecker] (db-index-checker) Unable to check for missing database indexes: java.sql.SQLRecoverableException: ORA-17008: Closed connection' >> "$WORK/d/log"
run; check "an \"Unable to check for missing database indexes\" warning: 0" indexes 0
echo 2026-12-15T12:00:00.3Z > "$WORK/d/started"
echo 'WARN  [org.keycloak.quarkus.runtime.storage.database.jpa.DatabaseIndexChecker] (db-index-checker) Invalid database index IDX_Y on table CLIENT (possibly from a failed concurrent creation).' > "$WORK/d/log"
run; check "an \"Invalid database index\" warning: 0" indexes 0
echo 2026-12-15T13:00:00.4Z > "$WORK/d/started"; : > "$WORK/d/log"; touch "$WORK/d/logs.fail"
run; check "Keycloak's log can't be read: 0" indexes 0
rm "$WORK/d/logs.fail"
run; check "  ... and 1 once it can, with no warning" indexes 1
rm "$WORK/d/id"

# The keep-alive's age, in hours, from STATE_DIR (#90).
keepalive() { grep -qx "keepalive_age_hours $1" "$WORK/beats"; }
check "no keep-alive state: no keep-alive age posted" sh -c '! grep -q keepalive_age_hours "$1/beats"' sh "$WORK"
echo $(( $(date -u +%s) - 60 * 3600 - 60 )) > "$WORK/state/keepalive-installed"
run; check "keep-alive installed 60 hours ago, never passed: 60 hours, so the alarm fires" keepalive 60
echo $(( $(date -u +%s) - 3 * 3600 - 60 )) > "$WORK/state/keepalive-passed"
run; check "keep-alive passed 3 hours ago: 3 hours" keepalive 3
echo garbage > "$WORK/state/keepalive-passed"; rm "$WORK/state/keepalive-installed"
run; check "an unreadable keep-alive time: no age posted" sh -c '! grep -q keepalive_age_hours "$1/beats"' sh "$WORK"
settings "https://example.com/not-a-bucket"
check "a BACKUP_BUCKET_URI that isn't a bucket's: refused" sh -c '! DEPLOYER_ENV="$1/deployer.env" OCI_CLI="$1/oci" LISTINGS="$1/l" "$2/backup-age.sh" >/dev/null 2>&1' sh "$WORK" "$HERE"

[ "$failures" -eq 0 ] && echo "ALL PASS" || echo "$failures FAILED"
exit "$failures"
