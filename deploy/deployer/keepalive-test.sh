#!/bin/sh
# shellcheck disable=SC2329,SC2016 # helpers run through check; $1 is the inner shell's
# Tests keepalive.sh offline, with stand-ins for Oracle's CLI and for Docker:
# a pass posts keepalive_ok 1 and records its time, with the password handed
# to the release's migrate image on stdin and never printed; no release, a
# missing image, a Vault read that fails, or a sign-in that fails each post
# 0 and record nothing; a second run while one holds the lock is refused; no
# work folder is left behind. The sign-in itself: test_keepalive.py, and
# tools/migrate/apply-check.sh against Oracle Free. Needs python3 and flock.
set -eu
cd "$(dirname "$0")"
HERE="$(pwd)"
WORK="$(mktemp -d)"
# shellcheck disable=SC2064 # expand now: the folder to remove is this one
trap "rm -rf '${WORK:?}'" EXIT
failures=0
check() { label="$1"; shift; if "$@"; then echo "PASS: $label"; else echo "FAIL: $label"; sed 's/^/    /' "$WORK/out" | tail -5; failures=$((failures + 1)); fi; }

PASSWORD="Ka1$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"
MIGRATE=ghcr.io/mk-imagine/namuroh-migrate@sha256:1111111111111111111111111111111111111111111111111111111111111111
# The stand-ins. Oracle's CLI: STUB/vault-fails fails the secret's read;
# each keepalive_ok posted goes to STUB/posts. Docker: STUB/no-image fails
# the image's inspect; STUB/run-exit is the container's exit code; what the
# container got on stdin goes to STUB/stdin, its arguments to STUB/args.
mkdir -p "$WORK/stub" "$WORK/state" "$WORK/run" "$WORK/bin"
cat > "$WORK/oci" <<'SH'
#!/bin/sh
case "$*" in
  *"get-secret-bundle-by-name"*"--secret-name db-keepalive"*)
    [ ! -f "$STUB/vault-fails" ] || { echo "stand-in: NotAuthorizedOrNotFound" >&2; exit 1; }
    printf '%s' "$STUB_PASSWORD" | base64 ;;
  *"metric-data post"*)
    echo "$*" | sed -n 's/.*"name": "keepalive_ok".*"value": \([0-9]*\).*/\1/p' >> "$STUB/posts" ;;
  *) echo "stand-in: unexpected $*" >&2; exit 1 ;;
esac
SH
cat > "$WORK/bin/docker" <<'SH'
#!/bin/sh
case "$1 $2" in
  "image inspect") [ ! -f "$STUB/no-image" ] ;;
  "run "*) echo "$*" > "$STUB/args"; cat > "$STUB/stdin"; exit "$(cat "$STUB/run-exit" 2>/dev/null || echo 0)" ;;
  *) echo "stand-in docker: unexpected $*" >&2; exit 1 ;;
esac
SH
chmod +x "$WORK/oci" "$WORK/bin/docker"
printf 'STATE_DIR=%s\nSETTINGS_FILE=%s\nVAULT_ID=ocid1.vault.oc1..x\nOCI_REGION=us-sanjose-1\nCOMPARTMENT_ID=ocid1.compartment.oc1..x\n' \
  "$WORK/state" "$WORK/settings.env" > "$WORK/deployer.env"
echo 'DB_DSN=(description=(address=(protocol=tcps)(port=1521)(host=adb.example.oraclecloud.com))(connect_data=(service_name=x_namuroh_low.adb.oraclecloud.com)))' > "$WORK/settings.env"
deployed() {
  mkdir -p "$WORK/state/records/abc"
  echo "ghcr.io/mk-imagine/namuroh-release@sha256:abc" > "$WORK/state/current"
  printf 'keycloak ghcr.io/mk-imagine/namuroh-keycloak@sha256:2222\nmigrate %s\n' "$MIGRATE" > "$WORK/state/records/abc/deploying"
}

keepalive() {
  rm -f "$WORK/stub/posts" "$WORK/stub/stdin" "$WORK/stub/args" "$WORK/state/keepalive-passed"
  PATH="$WORK/bin:$PATH" DEPLOYER_ENV="$WORK/deployer.env" OCI_CLI="$WORK/oci" STUB="$WORK/stub" \
    STUB_PASSWORD="$PASSWORD" KEEPALIVE_WORK_BASE="$WORK/run" "$HERE/keepalive.sh" > "$WORK/out" 2>&1
}
said() { grep -q "$1" "$WORK/out"; }
posted() { [ "$(cat "$WORK/stub/posts" 2>/dev/null)" = "$1" ]; }
nothing_recorded() { test ! -e "$WORK/state/keepalive-passed"; }
no_work_left() { [ -z "$(ls -A "$WORK/run")" ]; }
refused() { ! keepalive; }

check "no release deployed: the run fails" refused
check "  ... saying so" said "no release deployed yet"
check "  ... posting keepalive_ok 0" posted 0
check "  ... recording no pass" nothing_recorded

deployed
check "a deployed release: the run passes" keepalive
check "  ... posting keepalive_ok 1" posted 1
check "  ... recording its time" sh -c 'v="$(cat "$1/state/keepalive-passed")"; [ $(( $(date -u +%s) - v )) -lt 60 ]' sh "$WORK"
check "  ... in the release's migrate image, with the database's descriptor" \
  sh -c 'grep -q -- "--entrypoint python $2 -I /keepalive/keepalive.py" "$1/stub/args" && grep -q "DB_DSN=(description=" "$1/stub/args"' sh "$WORK" "$MIGRATE"
check "  ... the password on its stdin, nowhere in its arguments" \
  sh -c '[ "$(cat "$1/stub/stdin")" = "$2" ] && ! grep -q "$2" "$1/stub/args"' sh "$WORK" "$PASSWORD"
check "  ... and never printed" sh -c '! grep -q "$2" "$1/out"' sh "$WORK" "$PASSWORD"
check "  ... no work folder left behind" no_work_left

echo 1 > "$WORK/stub/run-exit"
check "a sign-in that fails after its retries: the run fails" refused
check "  ... posting keepalive_ok 0" posted 0
check "  ... recording no pass" nothing_recorded
check "  ... no work folder left behind" no_work_left
rm "$WORK/stub/run-exit"

touch "$WORK/stub/vault-fails"
check "a Vault read that fails: the run fails" refused
check "  ... naming the secret" said "can't read db-keepalive from Vault"
check "  ... without starting the container" test ! -e "$WORK/stub/args"
check "  ... posting keepalive_ok 0" posted 0
rm "$WORK/stub/vault-fails"

touch "$WORK/stub/no-image"
check "the release's migrate image missing: the run fails" refused
check "  ... saying so" said "migrate image isn't on this VM"
check "  ... posting keepalive_ok 0" posted 0
rm "$WORK/stub/no-image"

flock "$WORK/state/keepalive.lock" sh -c 'touch "$1/held"; while [ -e "$1/held" ]; do sleep 0.1; done' sh "$WORK" &
while [ ! -e "$WORK/held" ]; do sleep 0.1; done
check "a run while another holds the lock: refused" refused
check "  ... saying so" said "another keep-alive is running"
rm "$WORK/held"; wait

[ "$failures" -eq 0 ] && echo "ALL PASS" || echo "$failures FAILED"
exit "$failures"
