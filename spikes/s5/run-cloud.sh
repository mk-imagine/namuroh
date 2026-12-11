#!/usr/bin/env bash
# S5's cloud half, on namurim: namuroh-dev is the source, db2 on namurim the
# empty target. Needs .env and .env.cloud from cloud-env.sh. Writes
# out/results-cloud.txt.
set -uo pipefail
cd "$(dirname "$0")"
mkdir -p out && chmod 777 out
rm -f out/*.dmp
exec > >(tee out/results-cloud.txt) 2>&1

dc() { docker compose -f compose.yaml -f compose.cloud.yaml --env-file .env --env-file .env.cloud --profile tools --profile restored "$@"; }
tool() { dc run --rm --no-deps tool "$@" 2>&1 | grep -v -E '^ ?(Container|Network)'; }
section() { echo; echo "== $*"; }
fresh_target() { dc rm -sfv db2 keycloak2 >/dev/null 2>&1; dc up -d --wait db2 >/dev/null 2>&1; }
restored_keycloak() {
  local t=$SECONDS
  dc up -d --wait keycloak2 >/dev/null 2>&1 || { echo "FAIL keycloak2 didn't start"; dc logs keycloak2 | tail -20; return; }
  echo "INFO the restored Keycloak (runtime user, validate only, no realm import) was ready in $((SECONDS - t)) s"
}
REMAP=DATA:USERS

section "1. The cloud database, and the backup user's migrations"
dc build -q tool migrate keycloak2
dc run --rm --no-deps migrate 2>&1 | grep -E 'run |FAIL|up to date'
tool probe | grep -E '^(version|users|my Data Pump roles|schema MB)'
tool cleanup

section "2. Exports as ADMIN: plain, with a password, compressed, both"
tool export plain.dmp
tool export enc.dmp --encrypt
tool export small.dmp --compress
tool export enc-small.dmp --encrypt --compress

section "3. A scheduled job in the database, as db_backup with DATAPUMP_CLOUD_EXP"
tool schedule

section "4. Copy out over SQL; what each file shows in plain text"
for f in plain.dmp enc-small.dmp sched-invoker.dmp; do tool fetch "$f"; done

section "5. Restore the encrypted, compressed file into an empty Oracle Free on namurim"
fresh_target
tool put enc-small.dmp
echo "-- without the password:"; tool import enc-small.dmp --remap-tablespace $REMAP | head -4
fresh_target
tool put enc-small.dmp
echo "-- with a wrong password:"; tool import enc-small.dmp --password-env WRONG_PASSWORD --remap-tablespace $REMAP | head -4
fresh_target
tool put enc-small.dmp
echo "-- with the password:"; tool import enc-small.dmp --password-env DUMP_PASSWORD --remap-tablespace $REMAP
tool compare --remap-tablespace $REMAP
tool app-check
restored_keycloak
tool signin http://keycloak2:8080

section "6. Restore the scheduled job's file (db_backup's export)"
fresh_target
tool put sched-invoker.dmp
tool import sched-invoker.dmp --remap-tablespace $REMAP
tool compare --remap-tablespace $REMAP
restored_keycloak
tool signin http://keycloak2:8080

section "7. Clean up the cloud's DATA_PUMP_DIR"
tool cleanup
ls -l out/*.dmp | awk '{printf "%s %d bytes\n", $NF, $5}' | sed 's#out/##'
