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
#   release before lacks, unless told to accept them, and posts no
#   heartbeat: a refusal isn't a failure (#164); then it redeploys that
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
#   lock, as while an owner run has Keycloak stopped;
#   the deployer's own files (#233), run through launch.sh from a link to
#   an installed version: a record with new ones installs them by one
#   rename, keeping the version before, writes a new unit and enables its
#   new timer; the next run is the new version's, and ends its trial; a
#   record signed with another key installs nothing; a signed record with
#   an altered file, a key (the trust root) or a path out of the folder,
#   or naming other files than it carries, deploys but installs nothing,
#   with the key unchanged; a new deployer.sh that
#   doesn't parse, or fails its self-test, is never installed, nothing
#   left half-staged; one that passes both and then fails three runs is
#   rolled back by launch.sh, its units with it, and never installed again;
#   a fixed release then installs, names the unit it dropped, and keeps
#   two versions;
#   a rollback (#260) refused at its schema check, or failing after it,
#   leaves the deployer's files and units as they were, and the next run
#   posts deployer_files_ok 1; one that goes through installs the older
#   record's; a record that only its own deployer files can deploy fails
#   once, installing them, and the next run deploys it;
#   the timer's pass through launch.sh that finds the lock taken skips and
#   ends well, posting nothing and counting for nothing in a trial, between
#   failures that still count; a command given to launch.sh exits 75 (#164);
#   port 443 (ADR 0021, "Egress"), in the order production meets it: a
#   release with ways out deploys before the VM has the egress rules, its
#   reach not checked; once they're in, a deploy goes on when its ways out
#   alone reach the "registry", and is refused when another network does, or
#   a way out doesn't; with them in, a release with no way out, and a
#   rollback to one, are refused, nothing changed, until they're taken out.
# A stand-in registry that doesn't answer ends the test at once, with its
# log; two runs at once don't clash (#254).
# Its own registry, keys, Compose project and volumes, removed afterward.
# Needs only Docker (and python3, flock, which a VM has).
set -eu
cd "$(dirname "$0")"
HERE="$(pwd)"
ROOT="$(cd ../.. && pwd)"
RUN_ID="deployer-test-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
# The registry's port, at random; another if a program already holds it.
pick_port() { PORT=$((20000 + $(od -An -N2 -tu2 /dev/urandom | tr -d ' ') % 20000)) REG="127.0.0.1:$PORT"; }
pick_port
WORK="$(mktemp -d)"
REGISTRY_IMAGE="registry:3.0.0@sha256:6c5666b861f3505b116bb9aa9b25175e71210414bd010d92035ff64018f9457e"
BUSYBOX="busybox:1.37.0-musl@sha256:f6a95d611e0a8780fabdb2aec43e31275b2720dfefa3e41b16835bfc42454478"
COSIGN_IMAGE="ghcr.io/sigstore/cosign/cosign:v3.1.6@sha256:7d08ec40d6f6fd9ced81a498c367ee6d4dd90d73218f58a791f78661bdbef769"

# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() {
  docker rm -f "$RUN_ID-registry" "$RUN_ID-metadata" "$RUN_ID-outside" >/dev/null 2>&1 || true
  label="label=com.docker.compose.project=$RUN_ID"
  docker ps -aq --filter "$label" | xargs -r docker rm -f >/dev/null 2>&1 || true
  docker volume ls -q --filter "$label" | xargs -r docker volume rm -f >/dev/null 2>&1 || true
  docker network ls -q --filter "$label" | xargs -r docker network rm >/dev/null 2>&1 || true
  docker images -q --filter "reference=$RUN_ID-standin" | xargs -r docker rmi -f >/dev/null 2>&1 || true
  rm -rf "${WORK:?}"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

export COSIGN_NETWORK=host COSIGN_REGISTRY_FLAGS="--allow-http-registry" CRANE_FLAGS="--insecure"
export COSIGN_DOCKER_CONFIG="$WORK/docker"
mkdir -p "$COSIGN_DOCKER_CONFIG" && echo '{}' > "$COSIGN_DOCKER_CONFIG/config.json"
HERE="$ROOT/tools/release"
# shellcheck source=tools/release/crane.sh
. "$ROOT/tools/release/crane.sh"
HERE="$(pwd)"
registry_up() {
  for _ in $(seq 30); do
    crane catalog "$REG" >/dev/null 2>&1 && return 0
    [ "$(docker inspect -f '{{.State.Running}}' "$RUN_ID-registry" 2>/dev/null)" = true ] || return 1
    sleep 1
  done
  return 1
}
# The registry, on the host's network: the Docker daemon pulls from it at
# 127.0.0.1, and containers reach it at their network's gateway. Its debug
# server is off: the image's config puts it at :5001, which a second run at
# the same time would find taken, and the registry would stop (#254).
# It must answer before any test, or the test ends here saying why: a
# registry that couldn't start would otherwise fail a later step with no
# word. A port another program holds, as the system's own ephemeral ports
# can, stops it at once: then another port, up to 5 in all.
up=no
for try in 1 2 3 4 5; do
  docker run -d --name "$RUN_ID-registry" --network host -e "REGISTRY_HTTP_ADDR=0.0.0.0:$PORT" \
    -e REGISTRY_HTTP_DEBUG_ADDR= "$REGISTRY_IMAGE" >/dev/null
  if registry_up; then up=yes; break; fi
  if [ "$try" -eq 5 ] || ! docker logs "$RUN_ID-registry" 2>&1 | grep -q "listen tcp 0.0.0.0:$PORT: bind: address already in use"; then break; fi
  echo "the stand-in registry's port, $PORT, is taken; trying another" >&2
  docker rm -f "$RUN_ID-registry" >/dev/null
  pick_port
done
[ "$up" = yes ] || {
  echo "FAIL: the stand-in registry, $RUN_ID-registry, doesn't answer at $REG, so no test ran. Its log ends:"
  docker logs --tail 10 "$RUN_ID-registry" 2>&1 | sed 's/^/    /'
  exit 1
} >&2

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
# SOURCE, the compose file's folder: in testdata, or a path.
release() {
  key="$1" commit="$2" source="$3"; shift 3
  case "$source" in /*) ;; *) source="$HERE/testdata/$source" ;; esac
  released=""
  for pair in "$@"; do
    name="${pair%%=*}" v="${pair#*=}"
    ref="$(CRANE_WORK="$WORK" crane push "/work/standin-$v.tar" "$REG/namuroh-$name:sha-$commit" 2>/dev/null)"
    COSIGN_PRIVATE_KEY="$(cat "$WORK/keys/$key/cosign.key")" COSIGN_PASSWORD="pw-$key" \
      "$ROOT/tools/release/sign.sh" "$ref" "$commit" refs/heads/main >/dev/null 2>&1
    released="$released{\"name\": \"$name\"},"
  done
  previous="$("$ROOT/tools/release/last-record.sh" "$REG" "$WORK/keys/$key/cosign.pub" 2>/dev/null | sed -n 's/^previous=//p')"
  RELEASED="[${released%,}]" RELEASE_IMAGES="$HERE/testdata/images.json" RECORD_SOURCE="$source" \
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
FIREWALL_RULES=$WORK/docker-user.rules
EGRESS_HOST=$RUN_ID-outside
EGRESS_PORT=8443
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
not_in() { ! grep -q "$1" "$2"; }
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
before="$(beats)"
check "rollback (#93) over a newer schema: refused without the flag" refused rollback
check "  ... naming the migration R1 lacks" said "the schema is ahead of this release by: svc_test/v2.sql"
check "  ... with nothing run" added_is ""
check "  ... and R2 still current" is "$(current)" "$R2"
check "  ... posting no heartbeat (#164): a refusal, not a failed deploy" is "$(beats)" "$before"
check "  ... saying so" said "refused, not failed: no heartbeat posted"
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

# --- The deployer's own files, from the record (#233) -------------------------
# Laid out as install-deployer.sh lays them: INSTALL_LINK a link to a version
# in VERSIONS_DIR, this checkout's files, with the units it installed; runs
# through launch.sh, with a stand-in for systemctl that logs each call.
echo 2 > "$WORK/vault/dump_secret.version"
OPT="$WORK/opt"
mkdir -p "$OPT/versions" "$WORK/units"
# pack SRC: the version of the deployer's files a checkout at SRC holds,
# packed in WORK/packed/VERSION.
pack() {
  rm -rf "$WORK/pack" && mkdir -p "$WORK/pack" "$WORK/packed" &&
    v="$("$ROOT/tools/release/deployer-files.sh" pack "$1" "$WORK/pack")" &&
    rm -rf "${WORK:?}/packed/$v" && mv "$WORK/pack" "$WORK/packed/$v" && echo "$v"
}
V0="$(pack "$ROOT")"
cp -R "$WORK/packed/$V0" "$OPT/versions/$V0"
ln -s "$OPT/versions/$V0" "$OPT/namuroh"
cp "$HERE/launch.sh" "$OPT/launch.sh"
cp "$OPT/namuroh/deploy/deployer/"*.service "$OPT/namuroh/deploy/deployer/"*.timer "$WORK/units/"
printf '#!/bin/sh\necho "$*" >> "%s/systemctl.log"\n' "$WORK" > "$WORK/systemctl"
chmod 755 "$WORK/systemctl"
self_settings() {
  settings 192.0.2.1 80
  cat >> "$WORK/deployer.env" <<EOF
INSTALL_LINK=$OPT/namuroh
VERSIONS_DIR=$OPT/versions
UNIT_DIR=$WORK/units
SYSTEMCTL=$WORK/systemctl
EOF
}
self_settings
cp "$WORK/keys/A/cosign.pub" "$WORK/key-before"
launch() { DEPLOYER_ENV="$WORK/deployer.env" "$OPT/launch.sh" "$@" > "$WORK/out" 2>&1; }
launch_fails() { ! launch "$@"; }
exits() { want="$1"; shift; rc=0; "$@" || rc=$?; [ "$rc" -eq "$want" ]; }
installed() { v="$(readlink "$OPT/namuroh")"; echo "${v##*/}"; }
files_ok() { [ "$(posted deployer_files_ok)" = "deployer_files_ok $1" ]; }
systemctl_said() { grep -qx "$1" "$WORK/systemctl.log" 2>/dev/null; }
trial() { cat "$WORK/state/self/trial" 2>/dev/null || echo none; }
no_stage() { [ -z "$(find "$OPT/versions" -maxdepth 1 -name '.new.*')" ]; }
# checkout NAME: a checkout of the deployer's files alone, to change.
checkout() {
  d="$WORK/src-$1"
  rm -rf "$d" && mkdir -p "$d/deploy/deployer" && cp -R "$WORK/packed/$V0/." "$d/" && rm "$d/files.sha256" &&
    cp "$ROOT/deploy/deployer/files.txt" "$d/deploy/deployer/" && echo "$d"
}
# commit N: a made-up commit for the Nth record here.
commit() { printf 'c%039d' "$1"; }
# The images as they run, so a record changes nothing but what a test does.
ALL="keycloak=v2-2 keycloak-config=v2-2 migrate=v2-1 whoami=v3-1"
# shellcheck disable=SC2086 # the images are words
from() { # KEY COMMIT SOURCE [COMPOSE]: a record carrying SOURCE's deployer files
  export DEPLOYER_SOURCE="$3"
  release "$1" "$2" "${4:-release}" $ALL
  unset DEPLOYER_SOURCE
}

check "deployer files: a run through launch.sh, up to date" launch
check "  ... posts deployer_files_ok 1: the installed files are the running record's" files_ok 1
check "  ... the units already match: systemd untouched" test ! -e "$WORK/systemctl.log"
check "deployer files: a run outside INSTALL_LINK leaves them alone" ok
check "  ... saying so" said "this run leaves the deployer's files alone"

# The timer's pass while a deploy by hand holds the lock (#164): it skips,
# and the unit ends well, posting nothing. A command given to launch.sh
# that finds the lock taken wasn't done, so it still fails.
exec 8>"$WORK/state/lock"
flock -n 8
before="$(beats)"
check "the timer's pass, another deploy holding the lock: skips, and ends well" launch
check "  ... the deployer saying why" said "another deploy is running (it holds $WORK/state/lock), so this run skips"
check "  ... launch.sh saying it isn't a failure" said "this pass skipped; not a failure, and not counted toward a trial"
check "  ... posting nothing" is "$(beats)" "$before"
check "a deploy given to launch.sh, the lock taken: exits 75, as it wasn't done" exits 75 launch deploy "$(current)"
exec 8>&-

# A release changing the drill, and adding a unit and its timer.
S1="$(checkout s1)"
echo "# the drill, changed by a release (#233 test)" >> "$S1/deploy/deployer/drill.sh"
for u in service timer; do
  sed 's/backups: post the newest one.s age/a test unit (#233)/' "$S1/deploy/deployer/namuroh-backup-check.$u" > "$S1/deploy/deployer/namuroh-test.$u"
  echo "644 deploy/deployer/namuroh-test.$u" >> "$S1/deploy/deployer/files.txt"
done
V1="$(pack "$S1")"
R8="$(from A "$(commit 8)" "$S1")"
check "a record with new deployer files: deploys" launch
check "  ... installing them" said "installed the deployer's files, version $V1"
check "  ... INSTALL_LINK now names them" is "$(installed)" "$V1"
check "  ... so the drill is the record's" grep -q "changed by a release" "$OPT/namuroh/deploy/deployer/drill.sh"
check "  ... the version before kept, for a fallback" is "$(cat "$WORK/state/self/previous")" "$V0"
check "  ... and still there" test -f "$OPT/versions/$V0/deploy/deployer/deployer.sh"
check "  ... the new unit and timer written" test -f "$WORK/units/namuroh-test.timer"
check "  ... systemd reloaded" systemctl_said daemon-reload
check "  ... the new timer enabled and started" systemctl_said "enable --now namuroh-test.timer"
check "  ... and no other" is "$(grep -c enable "$WORK/systemctl.log")" 1
check "  ... the new version on trial: the run was the older one's" is "$(trial)" "$V1 0"
check "  ... deployer_files_ok 1" files_ok 1
check "  ... nothing half-staged" no_stage
check "  ... R8 current" is "$(current)" "$R8"
check "the next run: the new version, up to date" launch
check "  ... ends well, so its trial ends" is "$(trial)" none
check "  ... saying so" said "version $V1 ended well"

# Refusals: each deploys the record, if it verifies, and installs nothing.
S2="$(checkout s2)"
echo "# never installed (#233 test)" >> "$S2/deploy/deployer/drill.sh"
from B "$(commit 9)" "$S2" >/dev/null
check "deployer files in a record signed with another key: refused" launch_fails
check "  ... not installed" is "$(installed)" "$V1"
check "  ... the drill as it was" not_in "never installed" "$OPT/namuroh/deploy/deployer/drill.sh"

# A record holding files that don't match its own files.sha256.
cp -R "$WORK/packed/$V1" "$WORK/altered"
echo "# altered after packing (#233 test)" >> "$WORK/altered/deploy/deployer/drill.sh"
export RECORD_DEPLOYER_DIR="$WORK/altered"
# shellcheck disable=SC2086 # the images are words
R10="$(release A "$(commit 10)" release $ALL)"
unset RECORD_DEPLOYER_DIR
check "an altered deployer file in a signed record: the release deploys" launch
check "  ... its files refused" said "drill.sh doesn't match files.sha256: altered"
check "  ... not installed" is "$(installed)" "$V1"
check "  ... deployer_files_ok 1: the installed files are the version its signed files.sha256 names" files_ok 1
check "  ... R10 current" is "$(current)" "$R10"

# A record that carries a key, to replace the trust root; one that reaches
# for it by a path; and one whose release.json names other files.
n=100
for bad in deploy/cosign.pub deploy/deployer/cosign.pub "deploy/deployer/../../../keys/A/cosign.pub"; do
  rm -rf "$WORK/keyed" && cp -R "$WORK/packed/$V1" "$WORK/keyed"
  case "$bad" in *..*) ;; *) mkdir -p "$WORK/keyed/${bad%/*}" && cp "$WORK/keys/B/cosign.pub" "$WORK/keyed/$bad" ;; esac
  echo "644 $(sha256sum < "$WORK/keys/B/cosign.pub" | cut -c1-64) $bad" >> "$WORK/keyed/files.sha256"
  export RECORD_DEPLOYER_DIR="$WORK/keyed"
  n=$((n + 1))
  # shellcheck disable=SC2086 # the images are words
  release A "$(commit "$n")" release $ALL >/dev/null
  unset RECORD_DEPLOYER_DIR
  check "a signed record carrying a key as $bad: the release deploys" launch
  check "  ... its files refused" said "deployer-files.sh: "
  check "  ... not installed" is "$(installed)" "$V1"
  check "  ... the release key unchanged" cmp -s "$WORK/keys/A/cosign.pub" "$WORK/key-before"
done
export RECORD_DEPLOYER_DIR="$WORK/packed/$V1" RECORD_DEPLOYER_VERSION="$V0"
# shellcheck disable=SC2086 # the images are words
release A "$(commit 12)" release $ALL >/dev/null
unset RECORD_DEPLOYER_DIR RECORD_DEPLOYER_VERSION
check "release.json naming other deployer files than it carries: refused" launch
check "  ... saying why" said "release.json names deployer version $V0, but its files are $V1"

# A broken new deployer.sh: one that doesn't parse, and one whose
# self-test fails, are never installed.
S3="$(checkout s3)"
printf 'if then\n' >> "$S3/deploy/deployer/deployer.sh"
from A "$(commit 13)" "$S3" >/dev/null
check "a new deployer.sh that doesn't parse: the release deploys" launch
check "  ... it isn't installed" said "deploy/deployer/deployer.sh doesn't parse"
check "  ... INSTALL_LINK as it was" is "$(installed)" "$V1"
check "  ... nothing half-staged" no_stage
S4="$(checkout s4)"
# shellcheck disable=SC2016 # the script's own text
sed -i 's/^  say "self-test passed: $HERE"$/  die "self-test: broken on purpose (#233 test)"/' "$S4/deploy/deployer/deployer.sh"
from A "$(commit 14)" "$S4" >/dev/null
check "a new deployer.sh whose self-test fails: the release deploys" launch
check "  ... it isn't installed" said "the new deployer's self-test failed, so it isn't installed: deployer: self-test: broken on purpose"
check "  ... INSTALL_LINK as it was" is "$(installed)" "$V1"
check "  ... nothing half-staged" no_stage

# One that passes both, then fails every run: launch.sh falls back after
# three, to the version before, whose units come back with it. It fails
# just after it takes the lock, so a pass that finds the lock taken skips
# (#164).
S5="$(checkout s5)"
cp "$S1/deploy/deployer/namuroh-test.service" "$S1/deploy/deployer/namuroh-test.timer" "$S5/deploy/deployer/"
cp "$S1/deploy/deployer/files.txt" "$S5/deploy/deployer/files.txt"
cp "$S1/deploy/deployer/drill.sh" "$S5/deploy/deployer/drill.sh"
# shellcheck disable=SC2016 # the script's own text
sed -i 's/^WORK="$(mktemp -d .*$/die "broken on purpose (#233 test)"/' "$S5/deploy/deployer/deployer.sh"
echo "# changed by the broken release (#233 test)" >> "$S5/deploy/deployer/namuroh-drill.timer"
V5="$(pack "$S5")"
R15="$(from A "$(commit 15)" "$S5")"
check "a new deployer.sh that fails at run time: deployed, and installed" launch
check "  ... INSTALL_LINK names it" is "$(installed)" "$V5"
check "  ... its unit written" grep -q "the broken release" "$WORK/units/namuroh-drill.timer"
check "  ... on trial" is "$(trial)" "$V5 0"
check "its first run fails" launch_fails
check "  ... 1 of 3" is "$(trial)" "$V5 1"
exec 8>"$WORK/state/lock"
flock -n 8
before="$(beats)"
check "the timer's pass while a deploy holds the lock (#164): skips, and ends well" launch
check "  ... counting for nothing: neither a failure nor the trial's end" is "$(trial)" "$V5 1"
check "  ... posting nothing" is "$(beats)" "$before"
exec 8>&-
check "its second run fails" launch_fails
check "  ... 2 of 3: the skip between didn't break the run of failures" is "$(trial)" "$V5 2"
check "its third run fails" launch_fails
check "  ... and launch.sh falls back" said "FALLBACK: the deployer's new version, $V5, failed 3 runs in a row"
check "  ... INSTALL_LINK back on the version before" is "$(installed)" "$V1"
check "  ... the failed version marked" grep -qx "$V5" "$WORK/state/self/bad"
check "  ... its trial over" is "$(trial)" none
check "the next run: the version before, up to date" launch
check "  ... its own units back" cmp -s "$WORK/units/namuroh-drill.timer" "$OPT/versions/$V1/deploy/deployer/namuroh-drill.timer"
check "  ... systemd reloaded" is "$(tail -1 "$WORK/systemctl.log")" daemon-reload
check "  ... deployer_files_ok 0: the running record carries the failed version" files_ok 0
check "  ... R15 still current" is "$(current)" "$R15"
check "a deploy of R15 again: runs" launch deploy "$R15"
check "  ... but won't install the failed version" said "a fallback rolled it back"
check "  ... INSTALL_LINK as it was" is "$(installed)" "$V1"

# A fixed release, without the test unit: installed, and confirmed.
S6="$(checkout s6)"
echo "# fixed (#233 test)" >> "$S6/deploy/deployer/deployer.sh"
V6="$(pack "$S6")"
R16="$(from A "$(commit 16)" "$S6")"
check "a fixed release: deployed and installed" launch
check "  ... INSTALL_LINK names it" is "$(installed)" "$V6"
check "  ... naming the unit it dropped" said "unit namuroh-test.timer is no longer in the release"
check "  ... versions kept: its own and the one before" is "$(find "$OPT/versions" -mindepth 1 -maxdepth 1 -printf '%f\n' | sort | tr '\n' ' ')" "$(printf '%s\n' "$V1" "$V6" | sort | tr '\n' ' ')"
check "its first run: up to date, and confirmed" launch
check "  ... deployer_files_ok 1" files_ok 1
check "  ... R16 current" is "$(current)" "$R16"
check "  ... no trial" is "$(trial)" none

# --- A rollback, and the deployer's own files (#260) --------------------------
# A rollback installs the older record's files only once that record runs:
# refused at its schema check, or failed after it, the newer record still
# runs, and its files stay. Run as the runbook runs it, at the link.
at_link() { DEPLOYER_ENV="$WORK/deployer.env" "$OPT/namuroh/deploy/deployer/deployer.sh" "$@" > "$WORK/out" 2>&1; }
fails() { ! "$@"; }
# fail_step STEP: the stand-ins fail STEP from now on; none: no step.
fail_step() { docker run --rm -v "${RUN_ID}_events:/e" "$BUSYBOX" sh -c "echo $1 > /e/fail"; }
drill_timer_is() { cmp -s "$WORK/units/namuroh-drill.timer" "$OPT/versions/$1/deploy/deployer/namuroh-drill.timer"; }

# R17: new deployer files, a unit among them, and a migration R16 lacks.
S7="$(checkout s7)"
echo "# R17's drill (#260 test)" >> "$S7/deploy/deployer/drill.sh"
echo "# R17's drill timer (#260 test)" >> "$S7/deploy/deployer/namuroh-drill.timer"
V7="$(pack "$S7")"
ALL="keycloak=v2-2 keycloak-config=v2-2 migrate=v3-1 whoami=v3-1"
R17="$(from A "$(commit 17)" "$S7")"
check "a record with new deployer files and a migration: deploys" launch
check "  ... installing them" is "$(installed)" "$V7"
check "the next run: the new version, up to date" launch
check "  ... its trial over" is "$(trial)" none
check "  ... R17 current, R16 before it" is "$(current) $(cat "$WORK/state/previous")" "$R17 $R16"
before="$(beats)"
mark
check "rollback to R16, over R17's migration: refused" fails at_link rollback
check "  ... naming it" said "the schema is ahead of this release by: svc_test/v3.sql"
check "  ... nothing run" added_is ""
check "  ... R17 still current" is "$(current)" "$R17"
check "  ... no heartbeat" is "$(beats)" "$before"
check "  ... the deployer's files still R17's (#260)" is "$(installed)" "$V7"
check "  ... their units too" drill_timer_is "$V7"
check "  ... the version kept for a fallback as it was" is "$(cat "$WORK/state/self/previous")" "$V6"
check "  ... and no new trial" is "$(trial)" none
check "the next run: up to date" launch
check "  ... saying so" said "up to date"
check "  ... deployer_files_ok 1: the files are the running record's" files_ok 1

# Accepted, but failing after the schema check: the realm's step fails.
fail_step keycloak-config
mark
check "rollback with --accept-newer-schema, failing after its schema check: fails" fails at_link rollback --accept-newer-schema
check "  ... past the check" said "rolling back anyway"
check "  ... at the realm" said "keycloak-config failed"
check "  ... which ran, and failed" added_is "keycloak-config v2: failed"
check "  ... R17 still current" is "$(current)" "$R17"
check "  ... the deployer's files still R17's" is "$(installed)" "$V7"
check "  ... their units too" drill_timer_is "$V7"
check "  ... deploy_ok 0" beat 0
check "  ... deployer_files_ok 1" files_ok 1
fail_step none

mark
check "rollback with --accept-newer-schema: rolls back to R16" at_link rollback --accept-newer-schema
check "  ... the realm alone: only the runner differs" added_is "keycloak-config v2"
check "  ... R16 current" is "$(current)" "$R16"
check "  ... installing R16's deployer files, now that it runs" is "$(installed)" "$V6"
check "  ... saying so" said "installed the deployer's files, version $V6"
check "  ... their units too" drill_timer_is "$V6"
check "  ... deployer_files_ok 1" files_ok 1
check "  ... R16's version on trial" is "$(trial)" "$V6 0"
check "the next run: R16's version, holding after the rollback" launch
check "  ... saying so" said "holding after a rollback"
check "  ... ending its trial" is "$(trial)" none
check "  ... deployer_files_ok 1" files_ok 1

# An ordinary deploy still installs before its deploy steps (#233): a
# record whose compose file only its own plan.py allows fails once, at the
# allowlist, and the next run, the new version's, deploys it.
S8="$(checkout s8)"
sed -i 's/"cap_drop", "attach",/"cap_drop", "attach", "stdin_open",/' "$S8/deploy/deployer/plan.py"
V8="$(pack "$S8")"
mkdir -p "$WORK/stdin-open"
sed 's/^    command: \["serve", "whoami"\]$/&\n    stdin_open: true/' testdata/release/compose.yaml > "$WORK/stdin-open/compose.yaml"
check "the new plan.py allows stdin_open" grep -q '"stdin_open"' "$S8/deploy/deployer/plan.py"
check "  ... and the compose file asks for it" grep -q '^    stdin_open: true$' "$WORK/stdin-open/compose.yaml"
R18="$(from A "$(commit 18)" "$S8" "$WORK/stdin-open")"
check "a record only its own deployer files can deploy: fails, at the allowlist" launch_fails
check "  ... saying why" said "stdin_open isn't allowed"
check "  ... yet installs them, before the deploy steps" is "$(installed)" "$V8"
check "  ... on trial" is "$(trial)" "$V8 0"
check "  ... R16 still current" is "$(current)" "$R16"
check "  ... deployer_files_ok 0: not the running record's" files_ok 0
check "the next run, the new version's: deploys it" launch
check "  ... R18 current" is "$(current)" "$R18"
check "  ... its trial over" is "$(trial)" none
check "  ... deployer_files_ok 1" files_ok 1
check "  ... the hold after the rollback over" is "$(cat "$WORK/state/rolled-back-from" 2>/dev/null || echo none)" none

# --- What reaches port 443 (ADR 0021, "Egress") --------------------------------
# The VM's rules are the file infra/host/metadata-block.sh writes, by its own
# hand. In the firewall's place, a stand-in for the registry that a network
# reaches only when the two are joined.
vm_rules() { "$ROOT/infra/host/metadata-block.sh" --print "$@" > "$WORK/docker-user.rules"; }
outside() { docker network "$1" "${RUN_ID}_$2" "$RUN_ID-outside"; }
mkdir -p "$WORK/ways-out"
sed 's/^    command: \["serve", "whoami"\]$/&\n    networks: [default, exit]/' testdata/release/compose.yaml > "$WORK/ways-out/compose.yaml"
printf 'networks:\n  exit: {}\n' >> "$WORK/ways-out/compose.yaml"
check "the compose file with a way out: whoami joins it" grep -q '^    networks: \[default, exit\]$' "$WORK/ways-out/compose.yaml"

vm_rules
mark
check "the egress rules in, a release with no way out: refused" fails at_link deploy "$R18"
check "  ... saying why" said "this release has no way out that the VM's egress rules know"
check "  ... and what to do" said "Take those rules out first (deploy/README.md, \"The egress rules\")"
check "  ... nothing ran" added_is ""
vm_rules --metadata-only
R19="$(from A "$(commit 19)" "$S8" "$WORK/ways-out")"
check "the release that brings the ways out, before the VM's rules: deploys" launch
check "  ... saying what it didn't check" said "the VM's egress rules aren't in, so what reaches port 443 isn't checked"
check "  ... R19 current" is "$(current)" "$R19"
docker run -d --name "$RUN_ID-outside" --network "${RUN_ID}_exit" "$BUSYBOX" nc -lk -p 8443 -e true >/dev/null
vm_rules
check "the rules in, and holding: a deploy goes on" at_link deploy "$R19"
check "  ... saying what reaches it" said "port 443: in reach from the release's ways out alone (${RUN_ID}_exit)"
check "the timer's pass: up to date" launch
outside connect default
mark
check "the rules in, an ordinary network reaching port 443 all the same: refused" fails at_link deploy "$R19"
check "  ... naming it" said "a container on ${RUN_ID}_default reaches $RUN_ID-outside:8443: the egress rules (ADR 0021) don't hold; nothing deployed"
check "  ... nothing ran" added_is ""
check "  ... its heartbeat says it failed" beat 0
outside disconnect default
outside disconnect exit
mark
check "the rules in, a way out reaching nothing: refused, not taken for closed" fails at_link deploy "$R19"
check "  ... naming it" said "a container on ${RUN_ID}_exit, a way out, can't reach $RUN_ID-outside:8443; nothing deployed"
check "  ... nothing ran" added_is ""
outside connect exit
before="$(installed)"
mark
check "the rules in, a rollback past the ways out: refused" fails at_link rollback
check "  ... saying what to do" said "Take those rules out first"
check "  ... nothing ran" added_is ""
check "  ... R19 still current" is "$(current)" "$R19"
check "  ... the deployer's files as they were" is "$(installed)" "$before"
check "the next run: up to date" launch
vm_rules --metadata-only
check "the rules taken out: the rollback goes through" at_link rollback
check "  ... R18 current" is "$(current)" "$R18"
rm "$WORK/docker-user.rules"
check "no rules file at all: a deploy goes on, saying so" at_link deploy "$R18"
check "  ... saying so" said "the VM's egress rules aren't in"

[ "$failures" -eq 0 ] && echo "ALL PASS" || echo "$failures FAILED"
exit "$failures"
