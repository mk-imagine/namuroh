#!/bin/sh
# shellcheck disable=SC2329 # the helpers run through check
# The deployer's test (#92): the real deployer.sh, against real signed release
# records (tools/release/record.sh) in a throwaway registry, with stand-in
# images that log each step (testdata/standin). Checks:
#   a first deploy runs, in order: the migrations, Keycloak's owner run,
#   Keycloak, its realm, then whoami with its secret, as a file, and a
#   setting; a second run finds nothing to do;
#   a release changing whoami restarts whoami alone, after the migrations;
#   a rollback (#93) over a newer schema stops, naming the migrations the
#   release before lacks, unless told to accept them; then it redeploys that
#   release without its migrations, which its older runner would refuse, and holds there while main is still
#   the release rolled back from; the same release deployed as an ordinary
#   deploy is refused at the migrations; a newer release ends the hold;
#   a first install backs up nothing; a Keycloak upgrade (#206) backs up its
#   schema after the migrations, then runs the owner run; a backup that
#   fails or runs out of time stops the deploy before the owner run, with
#   Keycloak running as it was; a repair of a release an older deployer
#   deployed with Keycloak held restores what ran, and a deploy of it then
#   upgrades; a Keycloak older than its schema is kept as it runs, also
#   across a deploy of the running record; a rebuild at the schema's
#   version runs the owner run, with no backup;
#   a record signed with another key, a compose file asking for privileged
#   mode, a container that reaches the "metadata endpoint", and a probe that
#   can't run each stop the deploy with nothing changed;
#   after a "reboot" (every container stopped, every secret file gone), the
#   next run repairs the running release, without its migrations;
#   a secret's version (#169): the migrations get a secret and its Vault
#   version number, NAME.version, together; after a new version, a deploy
#   of the running record hands both over, new, with nothing else run;
#   every run posts its heartbeat: 1 when it ended well, 0 when it failed;
#   and keycloak_up (#175): 1 while Keycloak runs and its latest healthcheck
#   passed, 0 when its healthcheck fails or it's stopped and the run can't
#   start it, and nothing at all from a pass that finds a deploy holding the
#   lock, as while an owner run has Keycloak stopped.
# Its own registry, keys, Compose project and volumes, removed afterward.
# Needs only Docker (and python3, flock, which a VM has).
set -eu
cd "$(dirname "$0")"
HERE="$(pwd)"
ROOT="$(cd ../.. && pwd)"
RUN_ID="deployer-test-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
PORT=$((20000 + $(od -An -N2 -tu2 /dev/urandom | tr -d ' ') % 20000))
REG="127.0.0.1:$PORT"
WORK="$(mktemp -d)"
REGISTRY_IMAGE="registry:3.0.0@sha256:6c5666b861f3505b116bb9aa9b25175e71210414bd010d92035ff64018f9457e"
BUSYBOX="busybox:1.37.0-musl@sha256:f6a95d611e0a8780fabdb2aec43e31275b2720dfefa3e41b16835bfc42454478"
COSIGN_IMAGE="ghcr.io/sigstore/cosign/cosign:v3.1.6@sha256:7d08ec40d6f6fd9ced81a498c367ee6d4dd90d73218f58a791f78661bdbef769"

# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() {
  docker rm -f "$RUN_ID-registry" "$RUN_ID-metadata" >/dev/null 2>&1 || true
  label="label=com.docker.compose.project=$RUN_ID"
  docker ps -aq --filter "$label" | xargs -r docker rm -f >/dev/null 2>&1 || true
  docker volume ls -q --filter "$label" | xargs -r docker volume rm -f >/dev/null 2>&1 || true
  docker network ls -q --filter "$label" | xargs -r docker network rm >/dev/null 2>&1 || true
  docker images -q --filter "reference=$RUN_ID-standin" | xargs -r docker rmi -f >/dev/null 2>&1 || true
  rm -rf "${WORK:?}"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

# The registry, on the host's network: the Docker daemon pulls from it at
# 127.0.0.1, and containers reach it at their network's gateway.
docker run -d --name "$RUN_ID-registry" --network host -e "REGISTRY_HTTP_ADDR=0.0.0.0:$PORT" "$REGISTRY_IMAGE" >/dev/null
export COSIGN_NETWORK=host COSIGN_REGISTRY_FLAGS="--allow-http-registry" CRANE_FLAGS="--insecure"
export COSIGN_DOCKER_CONFIG="$WORK/docker"
mkdir -p "$COSIGN_DOCKER_CONFIG" && echo '{}' > "$COSIGN_DOCKER_CONFIG/config.json"
HERE="$ROOT/tools/release"
# shellcheck source=tools/release/crane.sh
. "$ROOT/tools/release/crane.sh"
HERE="$(pwd)"
for _ in $(seq 30); do crane catalog "$REG" >/dev/null 2>&1 && break; sleep 1; done

# Two key pairs: A, the release key; B, another.
for k in A B; do
  mkdir -p "$WORK/keys/$k"
  docker run --rm --user "$AS_CALLER" -e HOME=/tmp -e COSIGN_PASSWORD="pw-$k" -v "$WORK/keys/$k:/k" -w /k \
    "$COSIGN_IMAGE" generate-key-pair >/dev/null 2>&1
done

# The stand-ins: VERSION[-BUILD], each a distinct digest.
build() {
  docker build -q --build-arg "VERSION=${1%-*}" --build-arg "BUILD=${1#*-}" -t "$RUN_ID-standin:$1" testdata/standin >/dev/null
  docker save "$RUN_ID-standin:$1" -o "$WORK/standin-$1.tar"
}
for v in v1-1 v2-1 v1-2 v2-2 v3-1; do build "$v"; done

# release KEY COMMIT SOURCE NAME=VERSION...: pushes and signs each image for
# COMMIT, then publishes the record as main, as the release workflow does.
release() {
  key="$1" commit="$2" source="$3"; shift 3
  released=""
  for pair in "$@"; do
    name="${pair%%=*}" v="${pair#*=}"
    ref="$(CRANE_WORK="$WORK" crane push "/work/standin-$v.tar" "$REG/namuroh-$name:sha-$commit" 2>/dev/null)"
    COSIGN_PRIVATE_KEY="$(cat "$WORK/keys/$key/cosign.key")" COSIGN_PASSWORD="pw-$key" \
      "$ROOT/tools/release/sign.sh" "$ref" "$commit" refs/heads/main >/dev/null 2>&1
    released="$released{\"name\": \"$name\"},"
  done
  previous="$("$ROOT/tools/release/last-record.sh" "$REG" "$WORK/keys/$key/cosign.pub" 2>/dev/null | sed -n 's/^previous=//p')"
  RELEASED="[${released%,}]" RELEASE_IMAGES="$HERE/testdata/images.json" RECORD_SOURCE="$HERE/testdata/$source" \
    COSIGN_PRIVATE_KEY="$(cat "$WORK/keys/$key/cosign.key")" COSIGN_PASSWORD="pw-$key" \
    "$ROOT/tools/release/record.sh" "$REG" "$WORK/keys/$key/cosign.pub" "${previous:-none}" "$commit" refs/heads/main \
    > "$WORK/record.out" 2>&1 || { cat "$WORK/record.out"; exit 1; }
  sed -n 's/^record: //p' "$WORK/record.out"
}

# The deployer's settings, as the VM's setup script writes them.
mkdir -p "$WORK/vault"
SECRET="s3cret-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
printf '%s' "$SECRET" > "$WORK/vault/whoami_secret"
# A secret handed over with its version (#169), as the dump password is.
printf 'dump-v1' > "$WORK/vault/dump_secret"
echo 1 > "$WORK/vault/dump_secret.version"
DUMP="dump=dump-v1@1"
echo "TEST_SETTING=from-settings" > "$WORK/settings.env"
settings() {
  cat > "$WORK/deployer.env" <<EOF
REGISTRY=$REG
PUBLIC_KEY=$WORK/keys/A/cosign.pub
STATE_DIR=$WORK/state
SECRETS_DIR=$WORK/secrets
SETTINGS_FILE=$WORK/settings.env
SECRET_SOURCE=dir:$WORK/vault
PROJECT=$RUN_ID
RUN_DIR=$WORK
METADATA_HOST=$1
METADATA_PORT=$2
${3:+PROBE_IMAGE=$3}
COSIGN_NETWORK=host
COSIGN_REGISTRY_FLAGS=--allow-http-registry
CRANE_FLAGS=--insecure
COSIGN_DOCKER_CONFIG=$WORK/docker
HEARTBEAT_FILE=$WORK/heartbeats
EOF
}
# An unroutable address (TEST-NET-1): no container reaches it.
settings 192.0.2.1 80
deployer() { DEPLOYER_ENV="$WORK/deployer.env" "$HERE/deployer.sh" "$@" > "$WORK/out" 2>&1; }
# The stand-ins' log, without creating the volume before Compose does.
events() {
  docker volume inspect "${RUN_ID}_events" >/dev/null 2>&1 || return 0
  docker run --rm -v "${RUN_ID}_events:/e:ro" "$BUSYBOX" cat /e/log 2>/dev/null || true
}
current() { cat "$WORK/state/current" 2>/dev/null || true; }
# The pre-upgrade backup's stand-in: ok, fail or timeout (#206).
backup_mode() { docker run --rm -v "${RUN_ID}_events:/e" "$BUSYBOX" sh -c "echo $1 > /e/backup-mode"; }
kc_schema() { docker run --rm -v "${RUN_ID}_events:/e:ro" "$BUSYBOX" cat /e/kc-schema; }

failures=0
check() { # LABEL CONDITION...
  label="$1"; shift
  if "$@"; then echo "PASS: $label"
  else echo "FAIL: $label"; sed 's/^/    /' "$WORK/out" | tail -8; failures=$((failures + 1)); fi
}
# The log lines added since the mark, against the lines wanted.
mark() { events | wc -l > "$WORK/mark"; }
added_is() { [ "$(events | tail -n +"$(($(cat "$WORK/mark") + 1))")" = "$(printf '%s\n' "$@")" ]; }
said() { grep -q "$1" "$WORK/out"; }
ok() { deployer "$@"; }
refused() { ! deployer "$@"; }
is() { [ "$1" = "$2" ]; }
# The last heartbeat posted (ADR 0015): 1 for a run that ended well, 0 not.
posted() { grep "^$1 " "$WORK/heartbeats" 2>/dev/null | tail -1; }
beat() { [ "$(posted deploy_ok)" = "deploy_ok $1" ]; }
# The last keycloak_up posted (#175).
up() { [ "$(posted keycloak_up)" = "keycloak_up $1" ]; }
beats() { wc -l < "$WORK/heartbeats"; }
# The runtime Keycloak's container, and its latest healthcheck's exit code.
keycloak() { docker ps -q --filter "label=com.docker.compose.project=$RUN_ID" --filter label=com.docker.compose.service=keycloak | head -1; }
last_check() {
  docker inspect --format '{{with .State.Health}}{{range .Log}}{{.ExitCode}} {{end}}{{end}}' "$(keycloak)" | awk '{ print $NF }'
}
check_is() { for _ in $(seq 30); do [ "$(last_check)" = "$1" ] && return 0; sleep 1; done; return 1; }

C1=1111111111111111111111111111111111111111 C2=2222222222222222222222222222222222222222
C3=3333333333333333333333333333333333333333 C4=4444444444444444444444444444444444444444
C5=5555555555555555555555555555555555555555 C6=6666666666666666666666666666666666666666
C7=7777777777777777777777777777777777777777

R1="$(release A "$C1" release keycloak=v1-1 keycloak-config=v1-1 migrate=v1-1 whoami=v1-1)"
mark
check "first deploy: runs and records R1" ok
check "first deploy: migrations, owner run with no backup (no schema yet), Keycloak, realm, whoami with its secret and setting" \
  added_is "migrate v1 $DUMP" "keycloak-owner v1" "keycloak v1" "keycloak-config v1" "whoami v1 secret=$SECRET setting=from-settings"
check "first deploy: R1 is current" is "$(current)" "$R1"
check "first deploy: its heartbeat says it ended well" beat 1
check "first deploy: keycloak_up 1" up 1
check "the secret's file: readable by the container, in a folder only the deployer opens" \
  is "$(stat -c '%a' "$WORK/secrets" "$WORK/secrets/whoami_secret" | tr '\n' ' ')" "700 444 "
mark
check "a second run: up to date" ok
check "a second run: nothing ran" added_is ""

# Keycloak running, but failing its healthcheck (#175): its stand-in's
# readiness file gone. Docker's own status stays healthy for 30 retries.
docker exec "$(keycloak)" rm /tmp/ready
check "Keycloak failing its healthcheck: Docker's log shows it" check_is 1
check "Keycloak failing its healthcheck: the run is up to date" ok
check "  ... posting deploy_ok 1" beat 1
check "  ... and keycloak_up 0" up 0
check "  ... saying why" said "Keycloak isn't ready"
docker exec "$(keycloak)" touch /tmp/ready
check "Keycloak passing again: Docker's log shows it" check_is 0
check "Keycloak passing again: the run is up to date" ok
check "  ... and posts keycloak_up 1" up 1

# A deploy holding the lock, with Keycloak stopped as its owner run stops it:
# the timer's pass skips, and posts nothing, so no false 0.
docker stop "$(keycloak)" >/dev/null
exec 8>"$WORK/state/lock"
flock -n 8
before="$(beats)"
check "a deploy holding the lock, Keycloak stopped: the pass skips" refused
check "  ... saying why" said "another deploy is running"
check "  ... and posts nothing, so no keycloak_up 0" is "$(beats)" "$before"
exec 8>&-
mark
check "the lock released: the run repairs the stopped Keycloak" ok
check "  ... saying so" said "which lacks: service keycloak"
check "  ... starting Keycloak, then its realm" added_is "keycloak v1" "keycloak-config v1"
check "  ... and posts keycloak_up 1" up 1

R2="$(release A "$C2" release migrate=v2-1 whoami=v2-1)"
mark
check "a migration and whoami changed: deploys R2" ok
check "a migration and whoami changed: migrations and realm, then whoami alone" \
  added_is "migrate v2 $DUMP" "keycloak-config v1" "whoami v2 secret=$SECRET setting=from-settings"
check "a migration and whoami changed: R2 is current" is "$(current)" "$R2"

mark
check "rollback (#93) over a newer schema: refused without the flag" refused rollback
check "  ... naming the migration R1 lacks" said "the schema is ahead of this release by: svc_test/v2.sql"
check "  ... with nothing run" added_is ""
check "  ... and R2 still current" is "$(current)" "$R2"
check "rollback with --accept-newer-schema: redeploys R1" ok rollback --accept-newer-schema
check "  ... saying so" said "rolling back anyway"
check "rollback: skips the migrations, which R1's runner would refuse; whoami back to v1" \
  added_is "keycloak-config v1" "whoami v1 secret=$SECRET setting=from-settings"
check "rollback: says the migrations stay" said "not run by a rollback, and not undone"
check "rollback: R1 is current" is "$(current)" "$R1"
mark
check "after a rollback: the timer holds while main is still R2" ok
check "after a rollback: said so" said "holding after a rollback"
check "after a rollback: nothing ran" added_is ""
mark
check "R1 deployed as an ordinary deploy, not a rollback: its migrations refuse the newer schema" refused deploy "$R1"
check "  ... and it stops there" said "the migrations failed; services left as they were"
check "  ... with nothing else run" added_is ""

# Keycloak v2 over a v1 schema: an upgrade (#206). The backup runs after
# the migrations; until it passes, nothing touches Keycloak.
R3="$(release A "$C3" release keycloak=v2-1 keycloak-config=v2-1)"
kc_before="$(keycloak)"
backup_mode fail
mark
check "an upgrade, its backup failing: refused" refused
check "  ... saying it's an upgrade, backed up first" said "Keycloak v1 to v2: its schema is backed up first"
check "  ... and why it stopped" said "the backup of Keycloak's schema failed, so no owner run"
check "  ... after the migrations and the backup, nothing" added_is "migrate v2 $DUMP" "backup keycloak v1: failed"
check "  ... Keycloak still running, the same container" is "$(keycloak)" "$kc_before"
check "  ... its schema still v1" is "$(kc_schema)" v1
check "  ... R1 still current" is "$(current)" "$R1"
check "  ... its heartbeat says it failed" beat 0
check "  ... keycloak_up 1: Keycloak untouched" up 1
backup_mode timeout
mark
check "an upgrade, its backup running out of time: refused" refused
check "  ... saying why" said "didn't finish in 600 s"
check "  ... no owner run" added_is "migrate v2 $DUMP" "backup keycloak v1: timed out"
check "  ... Keycloak still running, the same container" is "$(keycloak)" "$kc_before"
check "  ... and R1 still current" is "$(current)" "$R1"

# Production's state before #206: an older deployer deployed R3 holding
# Keycloak back at v1. A repair (here, of the rendered files) restores what
# ran; it never upgrades.
d3="$WORK/state/records/${R3##*@sha256:}" d1="$WORK/state/records/${R1##*@sha256:}"
grep -v '^keycloak \|^keycloak-config ' "$d3/images" > "$d3/deploying"
grep '^keycloak \|^keycloak-config ' "$d1/deploying" >> "$d3/deploying"
rm -f "$d3/plan.json" "$d3/resolved.json"
echo "$R3" > "$WORK/state/current"
backup_mode ok
mark
check "R3 held by an older deployer, then repaired: runs" ok
check "  ... keeping Keycloak at v1, saying so" said "a repair restores only what ran: keeping Keycloak"
check "  ... no backup, no owner run; whoami moves to R3's v2" \
  added_is "keycloak-config v1" "whoami v2 secret=$SECRET setting=from-settings"
check "  ... Keycloak still running, the same container" is "$(keycloak)" "$kc_before"
mark
check "then a deploy of the running record: upgrades" ok deploy "$R3"
check "  ... saying it backs up first" said "backing up Keycloak's schema before its upgrade"
check "  ... migrations, the backup of the v1 schema, owner run, Keycloak v2, its realm" \
  added_is "migrate v2 $DUMP" "backup keycloak v1" "keycloak-owner v2" "keycloak v2" "keycloak-config v2"
check "  ... its schema now v2" is "$(kc_schema)" v2
check "  ... keycloak_up 1" up 1
check "a new release ends the hold after a rollback" is "$(cat "$WORK/state/rolled-back-from" 2>/dev/null || echo none)" none
mark
check "after the upgrade: up to date" ok
check "  ... nothing ran" added_is ""

# Keycloak can't go back: v1 over a v2 schema is kept at v2, as it runs.
R4A="$(release A "$C4" release keycloak=v1-2 keycloak-config=v1-2)"
kc_before="$(keycloak)"
mark
check "Keycloak v1 over a v2 schema: the rest deploys" ok
check "  ... keeping Keycloak, saying why" said "Keycloak v1 is older than its schema, at v2: keeping Keycloak"
check "  ... no backup, no owner run; the realm stays v2" added_is "migrate v2 $DUMP" "keycloak-config v2"
check "  ... R4A is current, as deployed" is "$(current)" "$R4A"
mark
check "a deploy of the running record, Keycloak kept: runs" ok deploy "$R4A"
check "  ... still keeping Keycloak at v2: same container, realm v2" added_is "migrate v2 $DUMP" "keycloak-config v2"
check "  ... Keycloak still running, the same container" is "$(keycloak)" "$kc_before"
check "  ... keycloak_up 1" up 1

R4="$(release A "$C7" release keycloak=v2-2 keycloak-config=v2-2)"
mark
check "Keycloak rebuilt at v2, its schema's version: deployed" ok
check "  ... owner run with no backup, Keycloak, then its realm" \
  added_is "migrate v2 $DUMP" "keycloak-owner v2" "keycloak v2" "keycloak-config v2"
check "  ... R4 is current" is "$(current)" "$R4"

# Another key's record can't build on ours, nor ours on it: all four images.
release B "$C5" release keycloak=v2-2 keycloak-config=v2-2 migrate=v2-1 whoami=v3-1 >/dev/null
mark
# Keycloak stopped, and a run that fails before it could start it again.
docker stop "$(keycloak)" >/dev/null
check "a record signed with another key: refused" refused
check "a record signed with another key: said why" said "the record doesn't verify"
check "a record signed with another key: nothing ran" added_is ""
check "a record signed with another key: R4 still current" is "$(current)" "$R4"
check "a record signed with another key: its heartbeat says it failed" beat 0
check "a record signed with another key, Keycloak stopped: keycloak_up 0" up 0
check "  ... saying why" said "Keycloak isn't running"

release A "$C5" privileged keycloak=v2-2 keycloak-config=v2-2 migrate=v2-1 whoami=v3-1 >/dev/null
check "privileged mode: refused by the allowlist" refused
check "privileged mode: said why" said "privileged isn't allowed"
check "privileged mode: nothing ran" added_is ""

release A "$C6" release whoami=v3-1 >/dev/null
# A stand-in "metadata endpoint" that every container on the project's
# network can reach, as production's would be without the firewall rule.
docker run -d --name "$RUN_ID-metadata" --network "${RUN_ID}_default" "$BUSYBOX" nc -lk -p 8080 -e true >/dev/null
settings "$RUN_ID-metadata" 8080
check "a container reaching the metadata endpoint: refused" refused
check "a container reaching the metadata endpoint: said why" said "the firewall rule (ADR 0013) is missing"
check "a container reaching the metadata endpoint: nothing ran" added_is ""
settings 192.0.2.1 80 "$RUN_ID-no-such-image:0"
check "a probe that can't run: refused, not taken for out of reach" refused
check "a probe that can't run: said why" said "couldn't check whether a container"
check "a probe that can't run: nothing ran" added_is ""
settings 192.0.2.1 80
check "the endpoint out of reach again: R6 deploys" ok
check "the endpoint out of reach again: Keycloak started again, then whoami v3" \
  added_is "migrate v2 $DUMP" "keycloak v2" "keycloak-config v2" "whoami v3 secret=$SECRET setting=from-settings"
check "the endpoint out of reach again: keycloak_up 1" up 1

# A reboot: /run is emptied, so the secrets are gone, and every container
# has stopped.
docker ps -q --filter "label=com.docker.compose.project=$RUN_ID" | xargs -r docker stop >/dev/null
find "$WORK/secrets" -type f -delete
mark
check "after a reboot: the deployer repairs the running release" ok
check "after a reboot: said what it lacked" \
  said "which lacks: secret dump_secret secret dump_secret.version secret whoami_secret service keycloak service whoami"
check "after a reboot: no migrations; Keycloak, its realm, and whoami with its secret" \
  added_is "keycloak v2" "keycloak-config v2" "whoami v3 secret=$SECRET setting=from-settings"
check "after a reboot: the secret is back" test -s "$WORK/secrets/whoami_secret"
mark
check "after the repair: up to date" ok
check "after the repair: said so" said "up to date"
check "after the repair: nothing ran" added_is ""
check "after the repair: its heartbeat says it ended well" beat 1
check "after the repair: keycloak_up 1" up 1

# A rotation (#169): a new version in Vault, then a deploy of the running
# record, with no new release.
printf 'dump-v2' > "$WORK/vault/dump_secret"
echo 2 > "$WORK/vault/dump_secret.version"
mark
check "a new version in Vault alone: up to date, nothing ran" ok
check "  ... nothing ran" added_is ""
R6="$(current)"
check "then a deploy of the running record: runs" ok deploy "$R6"
check "  ... the migrations get the new value and its version; nothing else restarts" \
  added_is "migrate v2 dump=dump-v2@2" "keycloak-config v2"
check "  ... both files written, readable by the container" \
  is "$(cat "$WORK/secrets/dump_secret.version"; stat -c '%a' "$WORK/secrets/dump_secret.version")" "$(printf '2\n444')"
check "  ... and the same record is still current" is "$(current)" "$R6"
echo x > "$WORK/vault/dump_secret.version"
check "a version that isn't a number: refused" refused deploy "$R6"
check "  ... saying why" said "secret dump_secret's version number isn't one"
check "  ... leaving the value as it was" is "$(cat "$WORK/secrets/dump_secret")" "dump-v2"

[ "$failures" -eq 0 ] && echo "ALL PASS" || echo "$failures FAILED"
exit "$failures"
