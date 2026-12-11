#!/usr/bin/env bash
# S5: every check, from empty databases. Writes out/results.txt.
# Needs .env (see README.md). Takes about 8 minutes.
set -uo pipefail
cd "$(dirname "$0")"
mkdir -p out && chmod 777 out
rm -f out/*.dmp
exec > >(tee out/results.txt) 2>&1

dc() { docker compose --profile tools --profile restored "$@"; }
tool() { dc run --rm tool "$@" 2>&1 | grep -v -E '^ ?Container'; }
section() { echo; echo "== $*"; }
fresh_target() { dc rm -sfv db2 keycloak2 >/dev/null 2>&1; dc up -d --wait db2 >/dev/null 2>&1; }
restored_keycloak() {
  local t=$SECONDS
  dc up -d --wait keycloak2 >/dev/null 2>&1 || { echo "FAIL keycloak2 didn't start"; dc logs keycloak2 | tail -20; return; }
  echo "INFO the restored Keycloak (runtime user, validate only, no realm import) was ready in $((SECONDS - t)) s"
}

section "1. Source: migrations, Keycloak with S3's realm, 10,000 rows"
dc down -v --remove-orphans >/dev/null 2>&1
dc build -q tool migrate keycloak
dc up -d --wait db db2 >/dev/null 2>&1
dc run --rm migrate 2>&1 | grep -E '^migrate'
dc up -d --wait keycloak >/dev/null 2>&1
tool seed 10000
tool signin http://keycloak:8080

section "2. Full restore into an empty database: export, copy out and in over SQL, import"
tool export full.dmp
tool fetch full.dmp
tool put full.dmp
tool import full.dmp
tool compare
tool app-check
restored_keycloak
tool signin http://keycloak2:8080
tool keys http://keycloak:8080 http://keycloak2:8080

section "3. Encryption and compression (Oracle Free has neither; see README)"
tool export enc.dmp --encrypt | sed 's/^export enc.dmp: FAILED/INFO export with a password: FAILED/'
tool export small.dmp --compress | sed 's/^export small.dmp: FAILED/INFO export compressed: FAILED/'

section "4. Export while a service writes: the restore holds exactly the rows at the export's SCN"
fresh_target
tool writer 50 > out/writer.txt &
sleep 3
tool export live.dmp | tee out/live.txt
wait
cat out/writer.txt
tool fetch live.dmp
tool put live.dmp
tool import live.dmp
tool consistent "$(grep -o 'at SCN [0-9]*' out/live.txt | grep -o '[0-9]*$')"

section "5. A scheduled job in the database, as a backup-only user"
tool schedule
fresh_target
tool fetch sched-invoker.dmp
tool put sched-invoker.dmp
tool import sched-invoker.dmp
tool compare
restored_keycloak
tool signin http://keycloak2:8080

section "6. Restore one service in place, while Keycloak keeps running on the same database"
tool damage
tool import sched-invoker.dmp --only SVC_GO --replace
tool compare --only SVC_GO
tool app-check
tool signin http://keycloak2:8080

section "7. Sizes"
ls -l out/*.dmp | awk '{printf "%s %d bytes\n", $NF, $5}' | sed 's#out/##'
docker image ls --format '{{.Repository}} {{.Size}}' | grep -E '^namuroh-s5-(tool|keycloak) '
dc ps --format '{{.Service}}' | sort | tr '\n' ' '; echo
dc stats --no-stream --format '{{.Name}} {{.MemUsage}}' | sed 's/^namuroh-s5-//'
