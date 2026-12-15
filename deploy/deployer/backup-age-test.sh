#!/bin/sh
# shellcheck disable=SC2329,SC2016 # helpers run through check; $1 and $2 are the inner shell's
# Tests backup-age.sh with a stand-in for Oracle's CLI, offline: the newest
# dump's age across nightly/ and monthly/, logs ignored; 9999 with no dump;
# nothing posted, and a failure, when the listing fails; a refusal of a
# BACKUP_BUCKET_URI that isn't one; the restore drill's age, in days, since
# its last pass or, before one, its install. Needs python3.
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
settings() {
  printf 'SETTINGS_FILE=%s\nCOMPARTMENT_ID=ocid1.compartment.oc1..x\nOCI_REGION=us-sanjose-1\n' "$WORK/settings.env" > "$WORK/deployer.env"
  printf 'BACKUP_BUCKET_URI=%s\n' "$1" > "$WORK/settings.env"
}
URI=https://objectstorage.us-sanjose-1.oraclecloud.com/n/axabc123/b/namuroh-backups/o/
run() { rm -f "$WORK/beats"; DEPLOYER_ENV="$WORK/deployer.env" OCI_CLI="$WORK/oci" LISTINGS="$WORK/l" \
  HEARTBEAT_FILE="$WORK/beats" "$HERE/backup-age.sh" > "$WORK/out" 2>&1; }
posted() { [ "$(cat "$WORK/beats" 2>/dev/null)" = "backup_age_hours $1" ]; }
near() { python3 -I -c 'import sys; v = float(open(sys.argv[1]).read().split()[1]); sys.exit(0 if abs(v - float(sys.argv[2])) < 0.2 else 1)' "$WORK/beats" "$1"; }

mkdir -p "$WORK/l"; settings "$URI"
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
settings "https://example.com/not-a-bucket"
check "a BACKUP_BUCKET_URI that isn't a bucket's: refused" sh -c '! DEPLOYER_ENV="$1/deployer.env" OCI_CLI="$1/oci" LISTINGS="$1/l" "$2/backup-age.sh" >/dev/null 2>&1' sh "$WORK" "$HERE"

[ "$failures" -eq 0 ] && echo "ALL PASS" || echo "$failures FAILED"
exit "$failures"
