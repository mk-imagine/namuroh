#!/usr/bin/env bash
# S5's cloud half, part 2, on namurim: the nightly job with Object Storage.
# The job runs in the database as db_backup, exports encrypted and
# compressed, uploads through the database's resource principal and deletes
# its local copy. The restore downloads the object again and imports it into
# an empty Oracle Free on namurim. Writes out/results-cloud-storage.txt.
set -uo pipefail
cd "$(dirname "$0")"
mkdir -p out && chmod 777 out
exec > >(tee out/results-cloud-storage.txt) 2>&1

dc() { docker compose -f compose.yaml -f compose.cloud.yaml --env-file .env --env-file .env.cloud --profile tools --profile restored "$@"; }
tool() { dc run --rm --no-deps tool "$@" 2>&1 | grep -v -E '^ ?(Container|Network)'; }
section() { echo; echo "== $*"; }
REMAP=DATA:USERS
NIGHTLY=nightly-$(date -u +%Y%m%dT%H%M).dmp

section "1. The resource principal (cloud migration 009) and the dump password"
dc build -q tool migrate
dc run --rm --no-deps migrate 2>&1 | grep -E 'run |FAIL|up to date'
tool set-dump-password

section "2. The nightly job, once"
tool backup-job "$NIGHTLY"
tool objects

section "3. The database can't delete a backup"
tool delete-object "$NIGHTLY"
tool objects | grep -c "^object $NIGHTLY:" | sed 's/^/INFO objects named so after the delete attempt: /'

section "4. Restore from the bucket into an empty Oracle Free on namurim"
tool download "$NIGHTLY" restore.dmp
tool fetch restore.dmp
dc rm -sfv db2 keycloak2 >/dev/null 2>&1; dc up -d --wait db2 >/dev/null 2>&1
tool put restore.dmp
tool import restore.dmp --password-env DUMP_PASSWORD --remap-tablespace $REMAP
tool compare --remap-tablespace $REMAP
tool app-check
t=$SECONDS; dc up -d --wait keycloak2 >/dev/null 2>&1 && echo "INFO the restored Keycloak was ready in $((SECONDS - t)) s"
tool signin http://keycloak2:8080

section "5. Clean up DATA_PUMP_DIR (the bucket keeps its objects)"
tool cleanup
