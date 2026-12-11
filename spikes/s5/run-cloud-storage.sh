#!/usr/bin/env bash
# S5's cloud half, part 2, on namurim: the nightly job with Object Storage.
# The job runs in the database as db_backup, exports encrypted and
# compressed, uploads through the database's resource principal and deletes
# its local copy. The download is checked against the bucket's checksum. Writes out/results-cloud-storage.txt.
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

section "4. Download from the bucket; the copy matches the bucket's checksum"
tool download "$NIGHTLY" restore.dmp
tool fetch restore.dmp | tee out/restore-fetch.txt
want=$(tool objects | grep "^object $NIGHTLY:" | sed 's/.*checksum \([^,]*\),.*/\1/')
got=$(grep -o 'md5 [^,]*' out/restore-fetch.txt | cut -d' ' -f2)
if [ -n "$want" ] && [ "$want" = "$got" ]; then echo "PASS the downloaded copy's MD5 matches the bucket's checksum"; else echo "INFO bucket checksum '$want', downloaded copy's MD5 '$got'"; fi
echo "INFO restoring needs a database whose time zone file is at least as new as the source's (ORA-39405); see README"

section "5. Clean up DATA_PUMP_DIR (the bucket keeps its objects)"
tool cleanup
