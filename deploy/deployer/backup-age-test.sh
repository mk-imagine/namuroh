#!/bin/sh
# shellcheck disable=SC2329,SC2016 # helpers run through check; $1 and $2 are the inner shell's
# Tests backup-age.sh with a stand-in for Oracle's CLI, offline: the newest
# dump's age across nightly/ and monthly/, logs and pre-upgrade/ ignored
# (#206); 9999 with no dump;
# nothing posted, and a failure, when the listing fails; a refusal of a
# BACKUP_BUCKET_URI that isn't one; the restore drill's age, in days, and the
# keep-alive's, in hours, each since its last pass or, before one, its
# install, the drill's from the data volume, surviving a wiped STATE_DIR,
# and 9999 when that volume's folder is missing (#165); the last drill's
# result, drill_last_ok, from the data volume, posted by every run until
# the next drill, nothing before the first, 0 for anything but 0 or 1; Keycloak's index check, from a stand-in for Docker's CLI (#142);
# Keycloak's memory (#24), from that stand-in, a stand-in metrics endpoint,
# and stand-in /proc and cgroup folders; quake watch's data's age and invalid
# runs, from that stand-in's quakes service (ADR 0021); the lottery's
# jackpots' age and stop, from its lottery service (ADR 0025); the
# certificates' lifetime left (ADR 0014), from a stand-in front door with CAs
# of its own; and the alarms that read those two, in infra/alerts.tf. Needs
# python3 and openssl.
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
# A post to Monitoring writes its --metric-data to $LISTINGS/posted.
cat > "$WORK/oci" <<'SH'
#!/bin/sh
if [ "$1" = monitoring ]; then
  while [ $# -gt 0 ]; do [ "$1" = --metric-data ] && printf '%s' "$2" > "$LISTINGS/posted"; shift; done
  exit 0
fi
prefix=""; while [ $# -gt 0 ]; do [ "$1" = --prefix ] && prefix="$2"; shift; done
f="$LISTINGS/$(echo "$prefix" | tr -d /)"
[ -f "$f.fail" ] && exit 1
cat "$f.json" 2>/dev/null || echo '{"data": []}'
SH
chmod +x "$WORK/oci"
# The stand-in Docker: a running Keycloak when $DOCKERS/id exists, started at
# $DOCKERS/started, as process $DOCKERS/pid, restarted $DOCKERS/restarts
# times, with $DOCKERS/log as its log since then and $DOCKERS/metrics as its
# management port's answer to GET /metrics. A running quakes service when
# $DOCKERS/quakes-id exists, its feed-status printing $DOCKERS/quakes-status,
# or failing, as before its job has read the state, with $DOCKERS/quakes.fail.
# A running lottery service likewise, with lottery-id, -status and .fail.
cat > "$WORK/docker" <<'SH'
#!/bin/sh
case "$1" in
  ps) case "$*" in
        *com.docker.compose.service=quakes*) cat "$DOCKERS/quakes-id" 2>/dev/null || true ;;
        *com.docker.compose.service=lottery*) cat "$DOCKERS/lottery-id" 2>/dev/null || true ;;
        *com.docker.compose.service=keycloak*) cat "$DOCKERS/id" 2>/dev/null || true ;;
      esac ;;
  inspect) echo "$(cat "$DOCKERS/started") $(cat "$DOCKERS/pid" 2>/dev/null) $(cat "$DOCKERS/restarts" 2>/dev/null)" ;;
  logs) [ -f "$DOCKERS/logs.fail" ] && exit 1; cat "$DOCKERS/log" ;;
  exec)
    if [ "$3" = /quakes ]; then
      [ "$2" = "$(cat "$DOCKERS/quakes-id" 2>/dev/null)" ] && [ "$4" = feed-status ] || exit 2
      # A failure's status is what counts, even after a line that would pass.
      if [ -f "$DOCKERS/quakes.fail" ]; then echo '0.3 0'; echo "feed-status: no state read yet" >&2; exit 1; fi
      cat "$DOCKERS/quakes-status"
    elif [ "$3" = python ]; then
      [ "$*" = "exec $(cat "$DOCKERS/lottery-id" 2>/dev/null) python -P -m lottery feed-status" ] || exit 2
      if [ -f "$DOCKERS/lottery.fail" ]; then echo 'on 0.3 0'; echo "the service doesn't answer" >&2; exit 1; fi
      cat "$DOCKERS/lottery-status"
    else
      [ -f "$DOCKERS/metrics" ] || exit 1; cat "$DOCKERS/metrics"
    fi ;;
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
  DOCKER_CLI="$WORK/docker" DOCKERS="$WORK/d" PROC_ROOT="$WORK/proc" CGROUP_ROOT="$WORK/cg" \
  PROXY_ADDR="${proxy:-}" SSL_CERT_FILE="$WORK/tls/trusted.pem" \
  HEARTBEAT_FILE="$WORK/beats" "$HERE/backup-age.sh" > "$WORK/out" 2>&1; }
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
cat > "$WORK/l/pre-upgrade.json" <<JSON
{"data": [{"name": "pre-upgrade/keycloak-26.8.2-a.dmp", "time-created": "$(ago 1)"}]}
JSON
run; check "a newer pre-upgrade backup of Keycloak's schema alone: ignored" near 5
rm "$WORK/l/pre-upgrade.json"
rm "$WORK/l/nightly.json"
run; check "only a monthly dump, 300 hours old" near 300
rm "$WORK/l/monthly.json"
run; check "no dump at all: 9999, so the alarm fires" posted 9999
touch "$WORK/l/nightly.fail"
check "a listing that fails: the run fails" sh -c '! DEPLOYER_ENV="$1/deployer.env" OCI_CLI="$1/oci" LISTINGS="$1/l" HEARTBEAT_FILE="$1/beats" "$2/backup-age.sh" >/dev/null 2>&1' sh "$WORK" "$HERE"
rm -f "$WORK/beats"
run || true; check "  ... and posts nothing" test ! -e "$WORK/beats"
rm "$WORK/l/nightly.fail"
# The drill's age, from DATA_STATE_DIR, on the data volume (#165).
mkdir -p "$WORK/state"; echo "STATE_DIR=$WORK/state" >> "$WORK/deployer.env"
drill() { grep -qx "drill_age_days $1" "$WORK/beats"; }
run; check "no DATA_STATE_DIR set: no drill age posted" sh -c '! grep -q drill_age_days "$1/beats"' sh "$WORK"
echo "DATA_STATE_DIR=$WORK/data" >> "$WORK/deployer.env"
run; check "no data-volume folder (the volume isn't mounted): 9999, so the alarm fires" drill 9999
check "  ... saying why" grep -q "no $WORK/data: is the data volume mounted at /data" "$WORK/out"
check "  ... and the backup's age still posted" grep -q '^backup_age_hours ' "$WORK/beats"
echo $(( $(date -u +%s) - 86400 - 60 )) > "$WORK/state/drill-passed"
run; check "  ... even with a pass left on the boot volume: 9999, never that" drill 9999
rm "$WORK/state/drill-passed"; mkdir "$WORK/data"
run; check "the folder, with no drill time in it: 9999" drill 9999
echo $(( $(date -u +%s) - 3 * 86400 - 60 )) > "$WORK/data/drill-installed"
run; check "installed 3 days ago, never passed: 3 days" drill 3
echo $(( $(date -u +%s) - 86400 - 60 )) > "$WORK/data/drill-passed"
run; check "passed a day ago: 1 day" drill 1
echo $(( $(date -u +%s) - 20 * 86400 )) > "$WORK/data/drill-passed"
rm -rf "$WORK/state"; mkdir "$WORK/state"
run; check "passed 20 days ago, then STATE_DIR wiped (a rebuilt VM): still 20 days" drill 20
echo $(( $(date -u +%s) - 40 * 86400 )) > "$WORK/data/drill-passed"
run; check "passed 40 days ago, installed 3 days ago: 40 days, so the alarm fires" drill 40
# The last drill's result, from the data volume, every hour.
last() { grep -qx "drill_last_ok $1" "$WORK/beats"; }
run; check "no drill result yet: no drill_last_ok posted" sh -c '! grep -q drill_last_ok "$1/beats"' sh "$WORK"
echo 0 > "$WORK/data/drill-result"
run; check "the last drill failed: drill_last_ok 0" last 0
run; check "  ... and again the next hour, until a drill passes" last 0
check "  ... saying so" grep -q "the last drill FAILED" "$WORK/out"
echo 1 > "$WORK/data/drill-result"
run; check "the last drill passed: drill_last_ok 1" last 1
echo x > "$WORK/data/drill-result"
run; check "a result that's neither 0 nor 1: drill_last_ok 0" last 0
rm "$WORK/data/drill-result"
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

# Keycloak's memory (#24), with STATE_DIR still set.
has() { grep -qx "$1 $2" "$WORK/beats"; }
lacks() { ! grep -q "^$1 " "$WORK/beats"; }
# endpoint STATUS LIVE PAUSE_SUM FULL FORCED: the management port's answer,
# with LIVE bytes retained of a 512 MiB cap, PAUSE_SUM seconds paused in all,
# FULL full collections for lack of room and FORCED asked for by jcmd.
endpoint() { cat > "$WORK/d/metrics" <<EOF
HTTP/1.0 $1 OK
Content-Type: application/openmetrics-text; version=1.0.0; charset=utf-8

# TYPE jvm_gc_pause_seconds summary
jvm_gc_pause_seconds_count{action="end of minor GC",cause="G1 Evacuation Pause",gc="G1 Young Generation"} 24.0
jvm_gc_pause_seconds_sum{action="end of minor GC",cause="G1 Evacuation Pause",gc="G1 Young Generation"} $3
jvm_gc_pause_seconds_count{action="end of major GC",cause="G1 Compaction Pause",gc="G1 Old Generation"} $4
jvm_gc_pause_seconds_sum{action="end of major GC",cause="G1 Compaction Pause",gc="G1 Old Generation"} 0.0
jvm_gc_pause_seconds_count{action="end of major GC",cause="Diagnostic Command",gc="G1 Old Generation"} $5
jvm_gc_pause_seconds_sum{action="end of major GC",cause="Diagnostic Command",gc="G1 Old Generation"} 0.0
jvm_gc_pause_seconds_max{action="end of minor GC",cause="G1 Evacuation Pause",gc="G1 Young Generation"} 0.0
jvm_gc_max_data_size_bytes 5.36870912E8
jvm_gc_live_data_size_bytes $2
process_uptime_seconds 3600.0
# EOF
EOF
}
# cgroup ANON MAX OOM_KILLS: Keycloak's cgroup, under system.slice, as the host sees it.
SCOPE=system.slice/docker-4f2a.scope
cgroup() {
  mkdir -p "$WORK/proc/1234" "$WORK/cg/$SCOPE"
  echo "0::/$SCOPE" > "$WORK/proc/1234/cgroup"
  printf 'anon %s\nfile 354746368\n' "$1" > "$WORK/cg/$SCOPE/memory.stat"
  echo "$2" > "$WORK/cg/$SCOPE/memory.max"
  printf 'low 0\nhigh 0\nmax 0\noom 0\noom_kill %s\n' "$3" > "$WORK/cg/system.slice/memory.events"
}
echo 4f2a > "$WORK/d/id"; echo 2026-12-15T14:00:00.5Z > "$WORK/d/started"; : > "$WORK/d/log"
echo 1234 > "$WORK/d/pid"; echo 0 > "$WORK/d/restarts"
endpoint 200 1.2E8 0.326 0 0; cgroup 734003200 1468006400 3
run; check "the retained heap over its cap: 0.224" has keycloak_heap_live_ratio 0.224
check "  ... anonymous memory over the limit: 0.500" has keycloak_anon_ratio 0.500
check "  ... and no counts on a first run, only their baselines" sh -c '! grep -qE "^(oom_kills|keycloak_restarts|keycloak_gc_pause_seconds|keycloak_full_gcs) " "$1/beats"' sh "$WORK"
run; check "an hour with nothing new: no OOM kill" has oom_kills 0
check "  ... no restart" has keycloak_restarts 0
check "  ... no pause" has keycloak_gc_pause_seconds 0
check "  ... and no full GC" has keycloak_full_gcs 0
endpoint 200 1.3E8 1.076 2 5
run; check "0.75 s more paused for GC in the same start: 0.75" has keycloak_gc_pause_seconds 0.75
check "  ... and 2 full GCs for lack of room, the 5 asked for by jcmd left out" has keycloak_full_gcs 2
cgroup 1250000000 1468006400 4; echo 1 > "$WORK/d/restarts"; echo 2026-12-15T15:00:00.6Z > "$WORK/d/started"
endpoint 200 4.5E8 0.05 1 0
run; check "an OOM kill in the hour: 1" has oom_kills 1
check "  ... a restart: 1" has keycloak_restarts 1
check "  ... the new start's GC counted from zero: 0.05 s, and 1 full GC" sh -c 'grep -qx "keycloak_gc_pause_seconds 0.05" "$1/beats" && grep -qx "keycloak_full_gcs 1" "$1/beats"' sh "$WORK"
check "  ... the retained heap over 80% of its cap: 0.838" has keycloak_heap_live_ratio 0.838
check "  ... and anonymous memory over 85% of the limit: 0.851" has keycloak_anon_ratio 0.851
cgroup 734003200 1468006400 1
run; check "fewer OOM kills than last time (a reboot): those since the boot, 1" has oom_kills 1
echo 9c3e > "$WORK/d/id"; echo 0 > "$WORK/d/restarts"
run; check "a new container, never restarted: 0 restarts" has keycloak_restarts 0
rm "$WORK/d/metrics"
run; check "metrics that can't be read: no heap or GC values" sh -c '! grep -qE "^(keycloak_heap_live_ratio|keycloak_gc_pause_seconds|keycloak_full_gcs) " "$1/beats"' sh "$WORK"
check "  ... the cgroup's still posted" has keycloak_anon_ratio 0.500
check "  ... and the reason given" grep -q "can't read Keycloak's metrics" "$WORK/out"
endpoint 503 1.2E8 0.05 1 0
run; check "a management port that answers 503: no heap value" lacks keycloak_heap_live_ratio
endpoint 200 1.2E8 0.05 1 0; echo max > "$WORK/cg/$SCOPE/memory.max"
run; check "no memory limit: no anonymous ratio" lacks keycloak_anon_ratio
check "  ... the heap's still posted" has keycloak_heap_live_ratio 0.224
echo 1468006400 > "$WORK/cg/$SCOPE/memory.max"; rm "$WORK/d/pid"
run; check "no process to find its cgroup by: no anonymous ratio or OOM kills" sh -c '! grep -qE "^(keycloak_anon_ratio|oom_kills) " "$1/beats"' sh "$WORK"
DEPLOYER_ENV="$WORK/deployer.env" OCI_CLI="$WORK/oci" LISTINGS="$WORK/l" DOCKER_CLI="$WORK/docker" DOCKERS="$WORK/d" \
  PROC_ROOT="$WORK/proc" CGROUP_ROOT="$WORK/cg" "$HERE/backup-age.sh" > "$WORK/out" 2>&1 || true
check "posted to Monitoring: one datapoint per value, each in namuroh, source backup-check" python3 -I -c '
import json, sys
posted = json.load(open(sys.argv[1]))
names = [m["name"] for m in posted]
assert len(names) == len(set(names)) and "backup_age_hours" in names and "keycloak_heap_live_ratio" in names, names
assert all(m["namespace"] == "namuroh" and m["dimensions"] == {"source": "backup-check"} and m["compartmentId"] and len(m["datapoints"]) == 1 for m in posted)
assert [m["datapoints"][0]["value"] for m in posted if m["name"] == "keycloak_heap_live_ratio"] == [0.224]
' "$WORK/l/posted"
rm "$WORK/d/id"
run; check "no running Keycloak: none of its memory values" sh -c '! grep -qE "^(keycloak_heap_live_ratio|keycloak_anon_ratio|oom_kills|keycloak_restarts|keycloak_gc_pause_seconds|keycloak_full_gcs) " "$1/beats"' sh "$WORK"

# The keep-alive's age, in hours, from STATE_DIR (#90).
keepalive() { grep -qx "keepalive_age_hours $1" "$WORK/beats"; }
check "no keep-alive state: no keep-alive age posted" sh -c '! grep -q keepalive_age_hours "$1/beats"' sh "$WORK"
echo $(( $(date -u +%s) - 60 * 3600 - 60 )) > "$WORK/state/keepalive-installed"
run; check "keep-alive installed 60 hours ago, never passed: 60 hours, so the alarm fires" keepalive 60
echo $(( $(date -u +%s) - 3 * 3600 - 60 )) > "$WORK/state/keepalive-passed"
run; check "keep-alive passed 3 hours ago: 3 hours" keepalive 3
echo garbage > "$WORK/state/keepalive-passed"; rm "$WORK/state/keepalive-installed"
run; check "an unreadable keep-alive time: no age posted" sh -c '! grep -q keepalive_age_hours "$1/beats"' sh "$WORK"
# Quake watch's data (ADR 0021), from the running quakes service.
quakes_none() { ! grep -qE '^quakes_(age_hours|invalid_runs) ' "$WORK/beats"; }
run; check "no running quakes service: neither quakes value posted" quakes_none
check "  ... saying why" grep -q "no running quakes service" "$WORK/out"
check "  ... and the backup's age still posted" grep -q '^backup_age_hours ' "$WORK/beats"
echo 7b1d > "$WORK/d/quakes-id"; echo '0.3 0' > "$WORK/d/quakes-status"
run; check "a healthy quakes service: its data's age, 0.3 hours" has quakes_age_hours 0.3
check "  ... and no invalid runs" has quakes_invalid_runs 0
echo '2.4 3' > "$WORK/d/quakes-status"
run; check "stale data and 3 invalid runs in a row: 2.4 and 3" sh -c 'grep -qx "quakes_age_hours 2.4" "$1/beats" && grep -qx "quakes_invalid_runs 3" "$1/beats"' sh "$WORK"
echo '12 0' > "$WORK/d/quakes-status"
run; check "a whole number of hours: 12" has quakes_age_hours 12
touch "$WORK/d/quakes.fail"
run; check "feed-status fails (no state read yet since its start): neither value" quakes_none
check "  ... saying why, with its reason" grep -q "can't give its feed status: feed-status: no state read yet" "$WORK/out"
rm "$WORK/d/quakes.fail"
for garbage in 'error: connection refused' '0.3' '0.3 0 extra' '-1 0' 'NaN 0' '' '0.3 0
0.4 0'; do
  printf '%s\n' "$garbage" > "$WORK/d/quakes-status"
  run; check "feed-status prints '$(printf '%s' "$garbage" | tr '\n' '|')': neither value" quakes_none
done
check "  ... saying why" grep -q "feed status isn't 'AGE_HOURS INVALID_RUNS'" "$WORK/out"
echo '0.3 0' > "$WORK/d/quakes-status"
DEPLOYER_ENV="$WORK/deployer.env" OCI_CLI="$WORK/oci" LISTINGS="$WORK/l" DOCKER_CLI="$WORK/docker" DOCKERS="$WORK/d" \
  PROC_ROOT="$WORK/proc" CGROUP_ROOT="$WORK/cg" "$HERE/backup-age.sh" > "$WORK/out" 2>&1 || true
check "quakes values posted to Monitoring as numbers, source backup-check" python3 -I -c '
import json, sys
posted = {m["name"]: m for m in json.load(open(sys.argv[1]))}
for name, value in (("quakes_age_hours", 0.3), ("quakes_invalid_runs", 0)):
    assert posted[name]["dimensions"] == {"source": "backup-check"}, posted[name]
    assert posted[name]["datapoints"][0]["value"] == value, posted[name]
' "$WORK/l/posted"
rm "$WORK/d/quakes-id"

# The lottery's current jackpots (ADR 0025), from the running lottery service.
lottery_none() { ! grep -qE '^lottery_(age_hours|stopped) ' "$WORK/beats" && grep -q '^backup_age_hours ' "$WORK/beats"; }
lottery() { has lottery_age_hours "$1" && has lottery_stopped "$2"; }
# Each alarm's own threshold, so neither it nor its metric's name can drift.
limit() { sed -n 's/^ *query *= "'"$1"'\[2h\]{source = \\"backup-check\\"}\.max() > \([0-9.]*\)"$/\1/p' ../../infra/alerts.tf; }
over() { awk -v m="$1" -v t="$(limit "$1")" '$1 == m && t != "" && $2 > t + 0 { hit = 1 } END { exit !hit }' "$WORK/beats"; }
under() { [ -n "$(limit "$1")" ] && grep -q "^$1 " "$WORK/beats" && ! over "$1"; }
quiet_both() { under lottery_age_hours && under lottery_stopped; }
run; check "no running lottery service: neither lottery value, and the backup's age still posted" lottery_none
check "  ... saying why" grep -q "no running lottery service" "$WORK/out"
echo 5e6f > "$WORK/d/lottery-id"; echo 'off 0 0' > "$WORK/d/lottery-status"
run; check "its job switched off: both posted, as 0" lottery 0 0
check "  ... saying so" grep -q "the lottery's job is switched off" "$WORK/out"
check "  ... and neither alarm fires" quiet_both
check "  ... while an absence alarm still watches (infra/alerts.tf)" grep -q 'lottery_age_hours\[2h\].*absent(3d)' ../../infra/alerts.tf
echo 'on 24.3 0' > "$WORK/d/lottery-status"
run; check "switched on, just before a daily run: 24.3 hours, not stopped" lottery 24.3 0
check "  ... saying so, in words true before the first good run too" grep -q "no whole read of the lottery's jackpots for 24.3 hours" "$WORK/out"
check "  ... and neither alarm fires" quiet_both
echo 'on 36.4 0' > "$WORK/d/lottery-status"
run; check "12 hours after a daily run that failed: 36.4 hours" lottery 36.4 0
check "  ... and the stale alarm fires" over lottery_age_hours
check "  ... alone" under lottery_stopped
echo 'on 0.2 1' > "$WORK/d/lottery-status"
run; check "its job has stopped itself: 1" lottery 0.2 1
check "  ... saying so" grep -q "the lottery's job has STOPPED itself" "$WORK/out"
check "  ... and the stopped alarm fires at once" over lottery_stopped
check "  ... alone" under lottery_age_hours
echo 'on 12 0' > "$WORK/d/lottery-status"
run; check "a whole number of hours: 12" lottery 12 0
touch "$WORK/d/lottery.fail"
run; check "feed-status fails (no answer, or no state read yet): neither value" lottery_none
check "  ... saying why, with its reason" grep -q "can't give its feed status: the service doesn't answer" "$WORK/out"
rm "$WORK/d/lottery.fail"
for garbage in 'on 13.4' '13.4 0' 'on 13.4 2' 'on 13.4 0 3' 'on -1 0' 'on NaN 0' 'on  0' 'ON 13.4 0' 'off 13.4 0' 'off 0 1' 'off' '' 'on 0.3 0
on 0.4 0'; do
  printf '%s\n' "$garbage" > "$WORK/d/lottery-status"
  run; check "feed-status prints '$(printf '%s' "$garbage" | tr '\n' '|')': neither value" lottery_none
done
check "  ... saying why" grep -q "feed status isn't 'FEED AGE_HOURS STOPPED'" "$WORK/out"
echo 'on 13.4 1' > "$WORK/d/lottery-status"
rm -f "$WORK/l/posted"
DEPLOYER_ENV="$WORK/deployer.env" OCI_CLI="$WORK/oci" LISTINGS="$WORK/l" DOCKER_CLI="$WORK/docker" DOCKERS="$WORK/d" \
  PROC_ROOT="$WORK/proc" CGROUP_ROOT="$WORK/cg" "$HERE/backup-age.sh" > "$WORK/out" 2>&1 || true
check "lottery values posted to Monitoring as numbers, source backup-check" python3 -I -c '
import json, sys
posted = {m["name"]: m for m in json.load(open(sys.argv[1]))}
for name, value in (("lottery_age_hours", 13.4), ("lottery_stopped", 1)):
    assert posted[name]["dimensions"] == {"source": "backup-check"}, posted[name]
    assert posted[name]["datapoints"][0]["value"] == value, posted[name]
' "$WORK/l/posted"
rm "$WORK/d/lottery-id"

# The certificates the front door serves (ADR 0014), from a stand-in for it.
left() { python3 -I -c 'import sys
left = [float(line.split()[1]) for line in open(sys.argv[1]) if line.startswith("certificate_left_ratio ")]
sys.exit(0 if len(left) == 1 and abs(left[0] - float(sys.argv[2])) < 0.002 else 1)' "$WORK/beats" "$1"; }
unposted() { ! grep -q '^certificate_left_ratio ' "$WORK/beats" && grep -q '^backup_age_hours ' "$WORK/beats"; }
run; check "no SITE_HOST or AUTH_HOST: no certificate value, and the backup's age still posted" unposted
check "  ... saying why" grep -q "no SITE_HOST or AUTH_HOST" "$WORK/out"
printf 'SITE_HOST=namuroh.test\nAUTH_HOST=auth.namuroh.test\n' >> "$WORK/settings.env"
# Three CAs: one named as Let's Encrypt's are, another the VM trusts, and one
# it doesn't. serve NAME DAYS_AGO DAYS_LEFT [CA] [FOR]: the front door's
# certificate for NAME from now on, made out to FOR.
mkdir "$WORK/tls"; : > "$WORK/tls/index"
cat > "$WORK/tls/cnf" <<EOF
[ca]
default_ca = own
[own]
database = $WORK/tls/index
new_certs_dir = $WORK/tls
rand_serial = yes
unique_subject = no
default_md = sha256
policy = any
copy_extensions = copy
x509_extensions = leaf
[any]
commonName = supplied
[leaf]
authorityKeyIdentifier = keyid
EOF
key() { openssl req -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes "$@" 2>/dev/null; }
ca() { key -x509 -days 2 -subj "/O=$2/CN=$1" -addext keyUsage=critical,keyCertSign -keyout "$WORK/tls/$1.key" -out "$WORK/tls/$1.crt"; }
ca le "Let's Encrypt"; ca other "Another CA"; ca unknown "Let's Encrypt"
cat "$WORK/tls/le.crt" "$WORK/tls/other.crt" > "$WORK/tls/trusted.pem"
day() { python3 -I -c 'import sys, time; print(time.strftime("%Y%m%d%H%M%SZ", time.gmtime(time.time() + 86400 * float(sys.argv[1]))))' "$1"; }
serve() {
  key -subj "/CN=${5:-$1}" -addext "subjectAltName=DNS:${5:-$1}" -keyout "$WORK/tls/leaf.key" -out "$WORK/tls/leaf.csr"
  openssl ca -batch -notext -config "$WORK/tls/cnf" -cert "$WORK/tls/${4:-le}.crt" -keyfile "$WORK/tls/${4:-le}.key" \
    -startdate "$(day "-$2")" -enddate "$(day "$3")" -in "$WORK/tls/leaf.csr" -out "$WORK/tls/leaf.crt" 2> "$WORK/tls/log" || { cat "$WORK/tls/log"; exit 1; }
  cat "$WORK/tls/leaf.key" "$WORK/tls/leaf.crt" > "$WORK/tls/$1.pem"
}
# It hangs up on a name with a .hangup file, leaves one with a .hang file
# waiting, and refuses one with no certificate, as Caddy does.
cat > "$WORK/front.py" <<'PY'
import os, socket, ssl, sys, time
folder = sys.argv[1]
def pick(sock, name, _):
    if os.path.exists(f"{folder}/{name}.hangup"):
        socket.socket.shutdown(sock, socket.SHUT_RDWR)
    if os.path.exists(f"{folder}/{name}.hang"):
        time.sleep(6)
    if not os.path.exists(f"{folder}/{name}.pem"):
        return ssl.ALERT_DESCRIPTION_INTERNAL_ERROR
    served = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    served.load_cert_chain(f"{folder}/{name}.pem")
    sock.context = served
front = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
front.sni_callback = pick
listener = socket.create_server(("127.0.0.1", 0))
with open(f"{folder}/port.new", "w") as f:
    f.write(str(listener.getsockname()[1]))
os.rename(f"{folder}/port.new", f"{folder}/port")
while True:
    try:
        front.wrap_socket(listener.accept()[0], server_side=True).close()
    except OSError:
        pass
PY
python3 -I "$WORK/front.py" "$WORK/tls" & front=$!
# shellcheck disable=SC2064 # expand now, as above
trap "kill $front 2>/dev/null || true; rm -rf '${WORK:?}'" EXIT
tries=0; until [ -f "$WORK/tls/port" ] || [ "$tries" -ge 50 ]; do tries=$((tries + 1)); sleep 0.1; done
proxy="127.0.0.1:$(cat "$WORK/tls/port")"
healthy() { serve namuroh.test 10 80; serve www.namuroh.test 20 70; serve auth.namuroh.test 15 75; }
healthy
run; check "three healthy certificates: the worst one's share left, www's 70 of 90 days" left 0.778
check "  ... each name asked" sh -c '[ "$(grep -c "namuroh.test.s certificate: 0\.[0-9]* of its lifetime left, until " "$1/out")" = 3 ]' sh "$WORK"
# The alarm's own threshold, so neither it nor the metric's name can drift.
under="$(sed -n 's/^ *query *= "certificate_left_ratio\[2h\]{source = \\"backup-check\\"}\.min() < \([0-9.]*\)"$/\1/p' ../../infra/alerts.tf)"
fires() { python3 -I -c 'import sys
left = [float(line.split()[1]) for line in open(sys.argv[1]) if line.startswith("certificate_left_ratio ")]
sys.exit(0 if left[0] < float(sys.argv[2]) else 1)' "$WORK/beats" "$under"; }
quiet() { [ -n "$under" ] && ! fires; }
check "an alarm reads the value (infra/alerts.tf), and another its absence" sh -c '[ -n "$1" ] && grep -q "certificate_left_ratio\[2h\].*absent(3d)" ../../infra/alerts.tf' sh "$under"
serve auth.namuroh.test 61 29
run; check "29 of 90 days left, the end of a normal renewal's window: 0.322" left 0.322
check "  ... and the alarm doesn't fire" quiet
serve auth.namuroh.test 70 20
run; check "20 of 90 days left, renewals failing for 10: 0.222" left 0.222
check "  ... and the alarm fires" fires
serve auth.namuroh.test 25 20
run; check "20 of 45 days left: 0.444, healthy, since it's a share" left 0.444
serve auth.namuroh.test 91 -1
run; check "an expired certificate: 0" left 0
check "  ... saying why" grep -q "auth.namuroh.test's certificate: none a visitor accepts: .*expired" "$WORK/out"
check "  ... and the alarm fires" fires
serve auth.namuroh.test 10 80 le elsewhere.test
run; check "a certificate for another name: 0" left 0
check "  ... saying why" grep -q "auth.namuroh.test's certificate: none a visitor accepts: .*not valid for 'auth.namuroh.test'" "$WORK/out"
serve auth.namuroh.test 10 80 unknown
run; check "a certificate from a CA the VM doesn't trust, whatever its name: 0" left 0
check "  ... saying why" grep -q "auth.namuroh.test's certificate: none a visitor accepts: .*unable to get local issuer certificate" "$WORK/out"
serve auth.namuroh.test 10 80 other
run; check "a trusted certificate that isn't Let's Encrypt's: 0" left 0
check "  ... saying why" grep -q "auth.namuroh.test's certificate: from 'Another CA', not Let's Encrypt" "$WORK/out"
rm "$WORK/tls/auth.namuroh.test.pem"
run; check "the proxy has no certificate for a name: 0" left 0
check "  ... saying why" grep -q "auth.namuroh.test's certificate: none a visitor accepts: .*internal error" "$WORK/out"
healthy; touch "$WORK/tls/www.namuroh.test.hangup"
run; check "a name the proxy hangs up on: no value, not the other two's" unposted
check "  ... saying why" grep -q "www.namuroh.test's certificate: can't ask: " "$WORK/out"
serve auth.namuroh.test 91 -1
run; check "  ... but 0 when another name's has expired" left 0
rm "$WORK/tls/www.namuroh.test.hangup"; healthy; touch "$WORK/tls/www.namuroh.test.hang"
run; check "a name the proxy never answers: no value, and the backup's age still posted" unposted
rm "$WORK/tls/www.namuroh.test.hang"
proxy=nonsense
run; check "a check that crashes: no value, and the backup's age still posted" unposted
check "  ... saying so" grep -q "the certificates' check failed" "$WORK/out"
proxy="127.0.0.1:$(cat "$WORK/tls/port")"
rm -f "$WORK/l/posted"
DEPLOYER_ENV="$WORK/deployer.env" OCI_CLI="$WORK/oci" LISTINGS="$WORK/l" DOCKER_CLI="$WORK/docker" DOCKERS="$WORK/d" \
  PROXY_ADDR="$proxy" SSL_CERT_FILE="$WORK/tls/trusted.pem" "$HERE/backup-age.sh" > "$WORK/out" 2>&1 || true
check "posted to Monitoring as a number, source backup-check" python3 -I -c '
import json, sys
m, = (m for m in json.load(open(sys.argv[1])) if m["name"] == "certificate_left_ratio")
assert m["dimensions"] == {"source": "backup-check"} and abs(m["datapoints"][0]["value"] - 0.778) < 0.002, m
' "$WORK/l/posted"
kill "$front"; wait "$front" 2>/dev/null || true
run; check "a proxy that doesn't answer: no value, and the backup's age still posted" unposted
check "  ... saying why" grep -q "auth.namuroh.test's certificate: can't ask: .*refused" "$WORK/out"

settings "https://example.com/not-a-bucket"
check "a BACKUP_BUCKET_URI that isn't a bucket's: refused" sh -c '! DEPLOYER_ENV="$1/deployer.env" OCI_CLI="$1/oci" LISTINGS="$1/l" "$2/backup-age.sh" >/dev/null 2>&1' sh "$WORK" "$HERE"

[ "$failures" -eq 0 ] && echo "ALL PASS" || echo "$failures FAILED"
exit "$failures"
