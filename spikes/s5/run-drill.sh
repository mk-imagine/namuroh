#!/usr/bin/env bash
# S5's restore drill, on namurim: restore a nightly backup from the bucket into
# a second Always Free database, compare it with namuroh-dev, and sign in
# through Keycloak running on it. Usage: ./run-drill.sh <object name>.
# Writes out/results-drill.txt.
set -uo pipefail
cd "$(dirname "$0")"
OBJECT=${1:?usage: run-drill.sh <object name in the bucket>}
mkdir -p out && chmod 777 out
exec > >(tee out/results-drill.txt) 2>&1

dc() { docker compose -f compose.yaml -f compose.cloud.yaml -f compose.drill.yaml --env-file .env --env-file .env.cloud --env-file .env.drill --profile tools --profile restored "$@"; }
tool() { dc run --rm --no-deps tool "$@" 2>&1 | grep -v -E '^ ?(Container|Network)'; }
section() { echo; echo "== $*"; }

section "1. The drill database fetches the backup from the bucket"
dc build -q tool keycloak2
t=$SECONDS
tool target-download "$OBJECT" drill.dmp

section "2. Import with the dump password"
tool import drill.dmp --password-env DUMP_PASSWORD

section "3. Compare with namuroh-dev"
tool compare
tool app-check

section "4. Keycloak on the restored database, and alice's sign-in"
dc rm -sf keycloak2 >/dev/null 2>&1
k=$SECONDS
if dc up -d --wait keycloak2 >/dev/null 2>&1; then echo "INFO the restored Keycloak (runtime user, validate only, no realm import) was ready in $((SECONDS - k)) s"; else echo "FAIL keycloak2 didn't start"; dc logs keycloak2 | grep -E "ERROR|ORA-" | tail -8; fi
tool signin http://keycloak2:8080
echo "INFO the drill took $((SECONDS - t)) s from the download to the sign-in"
dc stop keycloak2 >/dev/null 2>&1
