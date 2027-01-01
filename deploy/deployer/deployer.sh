#!/bin/sh
# The deployer (ADR 0011, ADR 0013, #92): deploys production's newest signed
# release record, whole and in order. systemd runs it as root every few
# minutes (namuroh-deployer.timer); nothing runs between deploys.
#
#   deployer.sh              deploy namuroh-release:main, if it isn't running;
#                            or, if it is, repair it: after a reboot, write
#                            its secrets again and start its services
#   deployer.sh deploy REF   deploy that record: a tag or @sha256:..., verified
#                            like any other
#   deployer.sh rollback [--accept-newer-schema]
#                            redeploy the record before the current one (#93),
#                            without its migrations: they're forward-only (ADR
#                            0003), and the older runner would refuse a schema
#                            ahead of its files. It first lists the migrations
#                            the older release lacks, and stops unless told
#                            to accept them. The timer then holds there until
#                            main names a newer record
#   deployer.sh self-test    exit 0 if this copy can run here: run by the
#                            deployer before it installs a record's copy
#                            (self-install.sh, #233); touches nothing
#
# Each deploy:
#   1. verifies the record's signature (main), then every image it lists;
#      then installs the deployer's own files the record carries (#233,
#      self-install.sh), which the next run uses; this run keeps its own.
#      A rollback installs them only at its end, once it has gone through
#      (#260);
#   2. renders the record's compose file in a sandbox (no network, nothing but
#      the record), and refuses anything but ordinary container settings
#      (plan.py check);
#   3. writes each secret a service names, from Vault, to a root-only
#      in-memory folder (ADR 0013); NAME.version, NAME's Vault version
#      number, from the same read (#169);
#   4. refuses to go on if a container can reach the metadata endpoint, or,
#      once the VM's egress rules are in, port 443 from any network but the
#      release's ways out (ADR 0021);
#   5. compares Keycloak's version with its schema's: newer is an upgrade;
#      older can't run on it, so Keycloak is held as it runs;
#   6. runs the migrations; for an upgrade, a backup of Keycloak's schema
#      (ADR 0004, #206), which must pass; then Keycloak's owner run,
#      Keycloak and its realm, then each other service, one at a time, each
#      stopped before its new version starts (ADR 0010).
#
# Settings: DEPLOYER_ENV (default /etc/namuroh/deployer.env), written by the
# VM's setup script (#126); see deploy/README.md.
set -eu
# By its real path, not INSTALL_LINK's: a run keeps its own version's files
# even when it installs a newer one (#233).
HERE="$(cd "$(dirname "$0")" && pwd -P)"
ENV_FILE="${DEPLOYER_ENV:-/etc/namuroh/deployer.env}"
[ -r "$ENV_FILE" ] || { echo "deployer: no settings at $ENV_FILE" >&2; exit 2; }
set -a
# shellcheck disable=SC1090 # the settings file is the VM's
. "$ENV_FILE"
set +a
: "${REGISTRY:?}" "${PUBLIC_KEY:?}" "${STATE_DIR:?}" "${SECRETS_DIR:?}" "${SETTINGS_FILE:?}" "${SECRET_SOURCE:?}"
PROJECT="${PROJECT:-namuroh}"
METADATA_HOST="${METADATA_HOST:-169.254.169.254}"
METADATA_PORT="${METADATA_PORT:-80}"
# The firewall's rules, as infra/host/metadata-block.sh wrote them, and the
# last of its egress rules, there only when they are (step 4).
FIREWALL_RULES="${FIREWALL_RULES:-/etc/namuroh/docker-user.rules}"
EGRESS_RULE="-A DOCKER-USER -j REJECT --reject-with icmp-port-unreachable"
# What those rules are checked with: the registry, which answers, since each
# run has just read a record from it.
EGRESS_HOST="${EGRESS_HOST:-${REGISTRY%%/*}}"
EGRESS_PORT="${EGRESS_PORT:-443}"
RELEASE_TOOLS="${RELEASE_TOOLS:-$HERE/../../tools/release}"
DOCKER_CLI_IMAGE="docker:29.10.2-cli@sha256:7033d6e9290fd5ef08d3844decb87257ec87670a62865d5be57f8fa10bbb3a08"
BUSYBOX_IMAGE="busybox:1.37.0-musl@sha256:f6a95d611e0a8780fabdb2aec43e31275b2720dfefa3e41b16835bfc42454478"
# Step 4's probe; tests replace it to see a probe that can't run.
PROBE_IMAGE="${PROBE_IMAGE:-$BUSYBOX_IMAGE}"
OCI_CLI_IMAGE="ghcr.io/oracle/oci-cli:20261209@sha256:4e34755e9e7515190a359b1e2ed227748d762428588aa4a52dbb7dc816f4c0e6"

say() { echo "deployer: $*"; }
die() { echo "deployer: $*" >&2; exit 1; }

# Before a record's copy of the deployer is installed, it must show it can
# run here (self-install.sh): its settings read, its own files there, the
# commands it needs. Nothing is written, locked or posted.
if [ "${1:-}" = self-test ]; then
  for f in "$HERE/plan.py" "$HERE/self-install.sh" "$RELEASE_TOOLS/verify.sh" "$RELEASE_TOOLS/cosign.sh" \
    "$RELEASE_TOOLS/crane.sh" "$RELEASE_TOOLS/deployer-files.sh"; do
    [ -f "$f" ] || die "self-test: no $f"
  done
  for c in docker python3 flock sha256sum; do command -v "$c" >/dev/null || die "self-test: no $c"; done
  # With no arguments, plan.py prints its usage and exits 2; anything else
  # means it doesn't load.
  rc=0; python3 -I "$HERE/plan.py" >/dev/null 2>&1 || rc=$?
  [ "$rc" -eq 2 ] || die "self-test: plan.py doesn't load (exit $rc)"
  say "self-test passed: $HERE"
  exit 0
fi

mkdir -p "$STATE_DIR/records"
exec 9>"$STATE_DIR/lock"
# A skip, not a failure: 75, not 1, so launch.sh counts it for nothing, and
# ends a timer pass well (#164). Nothing changed, nothing posted.
flock -n 9 || {
  echo "deployer: another deploy is running (it holds $STATE_DIR/lock), so this run skips: nothing changed, nothing posted" >&2
  exit 75
}

# A heartbeat after every run (ADR 0015): deploy_ok, 1 when the run ended
# well (deployed, repaired, or up to date) and 0 when it failed, in the
# metric namespace namuroh; none from a pass that skips (above) or a run
# that refuses (refuse, below). Two alarms watch it (infra/alerts.tf): one
# when every run fails for a while, one when it stops arriving at all, as
# when the VM is gone. Posted with Oracle's CLI on the host's network,
# through the VM's instance principal. No COMPARTMENT_ID: no heartbeat
# (HEARTBEAT_FILE collects them instead, "NAME VALUE" lines, for tests).
heartbeat() { # NAME VALUE...
  if [ -n "${HEARTBEAT_FILE:-}" ]; then
    while [ $# -ge 2 ]; do echo "$1 $2" >> "$HEARTBEAT_FILE"; shift 2; done
    return 0
  fi
  [ -n "${COMPARTMENT_ID:-}" ] || return 0
  now="$(date -u +%Y-%m-%dT%H:%M:%SZ)" data=""
  while [ $# -ge 2 ]; do
    data="$data${data:+, }{\"namespace\": \"namuroh\", \"compartmentId\": \"$COMPARTMENT_ID\", \"name\": \"$1\", \"dimensions\": {\"source\": \"deployer\"}, \"datapoints\": [{\"timestamp\": \"$now\", \"value\": $2}]}"
    shift 2
  done
  docker run --rm --network host "$OCI_CLI_IMAGE" monitoring metric-data post --auth instance_principal \
    --endpoint "https://telemetry-ingestion.${OCI_REGION:?set OCI_REGION}.oraclecloud.com" \
    --metric-data "[$data]" >/dev/null 2>&1 || echo "deployer: couldn't post its heartbeat" >&2
}

# keycloak_up (#175), posted with every heartbeat: 1 when the runtime
# Keycloak's container is running and its latest healthcheck passed (HTTP
# 200 from /health/ready, every 5 s: production's compose file), else 0.
# The latest result, from Docker's health log, not Docker's health status:
# with the 60 retries its start needs, the status turns unhealthy only after
# 5 to 10 minutes of failures. It runs here, holding the lock, so it never
# sees a deploy's owner run stop Keycloak on purpose; a pass that finds the
# lock taken exits above, posting nothing.
keycloak_up() {
  kc="$(docker ps -q --filter "label=com.docker.compose.project=$PROJECT" \
    --filter label=com.docker.compose.service=keycloak 2>/dev/null | head -1)" || kc=""
  state=""
  [ -z "$kc" ] || state="$(docker inspect --format \
    '{{.State.Status}}{{with .State.Health}}{{range .Log}} {{.ExitCode}}{{end}}{{end}}' "$kc" 2>/dev/null)" || state=""
  case "$state" in
    running*' 0') echo 1 ;;
    '') echo "deployer: Keycloak isn't running" >&2; echo 0 ;;
    *) echo "deployer: Keycloak isn't ready (state, then its last healthchecks' exit codes: $state)" >&2; echo 0 ;;
  esac
}

# This run's scratch space, in memory where /run is: the registry sign-in
# lives here, never on disk. On the way out, the heartbeat and keycloak_up,
# then the scratch space goes.
WORK="$(mktemp -d "${RUN_DIR:-/run}/namuroh-deployer.XXXXXX")"
# The version this run is, when it runs from INSTALL_LINK (#233): only then
# does it install the deployer's files and post deployer_files_ok.
SELF_ROOT=""
# deployer_files_ok (#233), posted with every heartbeat when this run is
# INSTALL_LINK's: 1 when the installed deployer's files are the version the
# running record carries, else 0, saying which: after send-deployer.sh from
# another commit, a refused install, a fallback, or a record from before
# #233.
files_ok() {
  rec="$(cat "$STATE_DIR/current" 2>/dev/null || true)"
  json="$STATE_DIR/records/${rec##*@sha256:}/files/release.json"
  want="$(python3 -I -c 'import json, sys
r = json.load(open(sys.argv[1]))
print(r.get("deployer", {}).get("version", ""), r.get("commit", ""))' "$json" 2>/dev/null || true)"
  have="$(readlink -f "$INSTALL_LINK" || true)"
  if [ -n "$rec" ] && [ "${want%% *}" = "${have##*/}" ]; then echo 1; return; fi
  echo "deployer: the installed deployer's files, version ${have##*/}, aren't the running record's (version ${want%% *}${want:+, commit ${want#* }}; record ${rec:-none}): deploy/README.md, \"The deployer's own files\"" >&2
  echo 0
}
# A refusal by design, as a rollback's over a newer schema (#164): exit 1,
# since what was asked wasn't done, but no heartbeat. It isn't a failed
# deploy, so not deploy_ok 0. Nor 1: it deployed nothing, and while the
# timer's runs are failing, a 1 would hide "deploys are failing".
REFUSED=no
refuse() { REFUSED=yes; die "$@"; }
finish() {
  rc=$?
  if [ "$rc" -eq 0 ]; then ok=1; else ok=0; fi
  if [ "$REFUSED" = yes ]; then
    say "refused, not failed: no heartbeat posted"
  elif [ -n "$SELF_ROOT" ]; then
    heartbeat deploy_ok "$ok" keycloak_up "$(keycloak_up)" deployer_files_ok "$(files_ok)"
  else
    heartbeat deploy_ok "$ok" keycloak_up "$(keycloak_up)"
  fi
  rm -rf "${WORK:?}"
  exit "$rc"
}
trap finish EXIT
DEPLOY_DIR="$HERE"
if [ -n "${INSTALL_LINK:-}" ]; then
  : "${VERSIONS_DIR:?set VERSIONS_DIR with INSTALL_LINK}"
  root="$(cd "$DEPLOY_DIR/../.." && pwd -P)"
  if [ "$(readlink -f "$INSTALL_LINK" || true)" = "$root" ]; then
    SELF_ROOT="$root"
    # Its own units, so a fallback (launch.sh) brings back its version's.
    DEPLOYER_ENV="$ENV_FILE" "$DEPLOY_DIR/self-install.sh" units "$SELF_ROOT" ||
      echo "deployer: couldn't make the units match this version's" >&2
  else
    say "running from $root, not $INSTALL_LINK's version: this run leaves the deployer's files alone"
  fi
fi
# A version installed from a record is on trial until a run of it gets this
# far (#233): launch.sh falls back after it fails TRIAL_RUNS times first.
confirm_self() {
  [ -n "$SELF_ROOT" ] && [ -f "$STATE_DIR/self/trial" ] || return 0
  [ "$(cut -d' ' -f1 "$STATE_DIR/self/trial")" = "${SELF_ROOT##*/}" ] || return 0
  rm -f "$STATE_DIR/self/trial"
  say "this deployer, version ${SELF_ROOT##*/}, verified a record: it works, so no fallback"
}
# crane.sh and cosign.sh take HERE as their own folder.
HERE="$RELEASE_TOOLS"
# shellcheck source=tools/release/crane.sh
. "$RELEASE_TOOLS/crane.sh"

# A secret, by name, on stdout: Vault's current version. With a file as
# well, its version number goes there, from the same read (#169), so the
# two always agree. A dir: source keeps it in NAME.version beside NAME.
read_secret() {
  case "$SECRET_SOURCE" in
    vault)
      : "${VAULT_ID:?set VAULT_ID, the vault OCID}"
      # On the host's network, which the firewall rule leaves alone (ADR 0013).
      docker run --rm --network host "$OCI_CLI_IMAGE" secrets secret-bundle get-secret-bundle-by-name \
        --auth instance_principal ${OCI_REGION:+--region "$OCI_REGION"} --vault-id "$VAULT_ID" --secret-name "$1" |
        python3 -I -c 'import base64, json, sys
d = json.load(sys.stdin)["data"]
if len(sys.argv) > 1:
    open(sys.argv[1], "w").write("%d\n" % d["version-number"])
sys.stdout.buffer.write(base64.b64decode(d["secret-bundle-content"]["content"]))' ${2:+"$2"} ;;
    dir:*) cat "${SECRET_SOURCE#dir:}/$1" && { [ -z "${2:-}" ] || cat "${SECRET_SOURCE#dir:}/$1.version" > "$2"; } ;;
    *) die "SECRET_SOURCE is vault or dir:PATH, not $SECRET_SOURCE" ;;
  esac
}

if [ -n "${REGISTRY_USER:-}" ]; then
  export DOCKER_CONFIG="$WORK/docker" COSIGN_DOCKER_CONFIG="$WORK/docker"
  mkdir -m 700 "$DOCKER_CONFIG"
  read_secret deployer-registry-token |
    docker login "${REGISTRY%%/*}" -u "$REGISTRY_USER" --password-stdin >/dev/null ||
    die "can't sign in to ${REGISTRY%%/*}"
fi

# Compose on this host, always from a rendered file, never reading a .env.
compose() {
  docker compose -p "$PROJECT" --project-directory "$RECORD" --env-file /dev/null -f "$RECORD/resolved.json" "$@"
}

# render IMAGES: the record's compose file, interpolated with the images in
# IMAGES ("NAME REF" lines), the settings and SECRETS_DIR, in a container that
# sees only the record. Then the allowlist.
render() {
  images_file="$1"
  set --
  while read -r name ref; do
    set -- "$@" -e "IMAGE_$(printf '%s' "$name" | tr '[:lower:]-' '[:upper:]_')=$ref"
  done < "$images_file"
  docker run --rm --network none -v "$RECORD/files:/r:ro" -w /r --env-file "$SETTINGS_FILE" \
    -e "SECRETS_DIR=$SECRETS_DIR" "$@" "$DOCKER_CLI_IMAGE" \
    docker compose -p "$PROJECT" -f compose.yaml --profile '*' config --format json > "$RECORD/resolved.json" ||
    die "the record's compose file doesn't render"
  # The images being deployed: the record's, or with Keycloak held back.
  python3 -I -c 'import json, sys
print(json.dumps({"images": dict(line.split() for line in open(sys.argv[1]) if line.strip())}))' \
    "$images_file" > "$RECORD/deploying.json"
  python3 -I "$DEPLOY_DIR/plan.py" check "$RECORD/resolved.json" "$RECORD/deploying.json" "$SECRETS_DIR" \
    > "$RECORD/plan.json" || die "the record's compose file asks for more than ordinary settings; nothing deployed"
  say "rendered the compose file; the allowlist passed"
}

# newer A B: whether version A sorts after version B (26.10.0 after 26.9.1).
newer() { [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | tail -1)" = "$1" ]; }
plan() { python3 -I -c 'import json, sys; print("\n".join(json.load(open(sys.argv[1]))[sys.argv[2]]))' "$RECORD/plan.json" "$1"; }
image_of() { sed -n "s/^$1 //p" "$2"; }
running_record() { cat "$STATE_DIR/current" 2>/dev/null || true; }
has_service() { plan services | grep -qx "$1"; }
has_step() { plan steps | grep -qx "$1"; }

# connects NETWORK HOST PORT: whether a container there can. nc exits 0 when
# it connects and 1 when it can't; anything else means the probe itself
# didn't run, which proves nothing either way, so the deploy stops.
connects() {
  rc=0
  docker run --rm --network "$1" "$PROBE_IMAGE" nc -z -w 3 "$2" "$3" >/dev/null 2>&1 || rc=$?
  [ "$rc" -le 1 ] || die "couldn't check whether a container on $1 reaches $2:$3 (the probe exited $rc); nothing deployed"
  return "$rc"
}

# The deployer's own files, from the verified record (#233), for the next
# run; this one goes on with its own. A repair restores what runs, and
# leaves them be, so does a run outside INSTALL_LINK. A refusal doesn't stop
# the deploy: deployer_files_ok says so.
install_self() {
  [ -n "$SELF_ROOT" ] && [ "${SKIP_MIGRATIONS:-}" != repair ] || return 0
  want="$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1])).get("deployer", {}).get("version", ""))' \
    "$RECORD/files/release.json")"
  if [ -z "$want" ] || [ ! -d "$RECORD/files/deployer" ]; then
    say "the record carries no deployer files (it predates #233): the installed ones stay"
  elif ! DEPLOYER_ENV="$ENV_FILE" "$DEPLOY_DIR/self-install.sh" install "$RECORD/files/deployer" "$want" 2>"$WORK/err"; then
    cat "$WORK/err" >&2
    say "the record's deployer files weren't installed; the installed ones stay: $(tail -1 "$WORK/err")"
  fi
}

deploy() {
  record="$1"
  digest="${record##*@sha256:}"
  RECORD="$STATE_DIR/records/$digest"
  say "deploying $record"
  # What runs now, read before this deploy rewrites its own record's files,
  # as a repair or a redeploy of the running record does.
  previous="$(running_record)"
  previous_images="$STATE_DIR/records/${previous##*@sha256:}/deploying"
  if [ -n "$previous" ] && [ -f "$previous_images" ]; then cp "$previous_images" "$WORK/running"; else : > "$WORK/running"; fi

  # 1. The record, then each image, from main and signed by our key.
  "$RELEASE_TOOLS/verify.sh" "$PUBLIC_KEY" "$record" >/dev/null 2>"$WORK/err" ||
    die "the record doesn't verify; nothing deployed: $(tail -1 "$WORK/err")"
  mkdir -p "$RECORD/files"
  crane export "$record" - | tar -xf - -C "$RECORD/files"
  [ -f "$RECORD/files/release.json" ] && [ -f "$RECORD/files/compose.yaml" ] ||
    die "the record holds no release.json and compose.yaml"
  python3 -I "$DEPLOY_DIR/plan.py" images "$RECORD/files/release.json" "$REGISTRY" > "$RECORD/images" ||
    die "the record's images aren't ours, by digest"
  while read -r name ref; do
    "$RELEASE_TOOLS/verify.sh" "$PUBLIC_KEY" "$ref" >/dev/null 2>"$WORK/err" ||
      die "image $name doesn't verify; nothing deployed: $(tail -1 "$WORK/err")"
  done < "$RECORD/images"
  say "verified the record and its $(wc -l < "$RECORD/images") images"
  confirm_self

  # 1b. The deployer's own files (install_self), before the deploy steps,
  #     so a deploy that fails later still brings the record's: the timer
  #     tries main's record again, and the next run is theirs. Then a record
  #     that only the new files can deploy, as one a widened allowlist lets
  #     through, fails once, and deploys at the next run. Not a rollback's:
  #     see its end.
  if [ "${SKIP_MIGRATIONS:-}" != rollback ]; then install_self; fi

  # 2. Rendered in the sandbox, and checked.
  cp "$RECORD/images" "$RECORD/deploying"
  render "$RECORD/deploying"
  compose --profile '*' pull --quiet

  # 3. Each secret a service names, from Vault, to the in-memory folder;
  #    NAME.version with NAME, from the same read (plan.py requires NAME).
  ( umask 077; mkdir -p "$SECRETS_DIR" )
  chmod 700 "$SECRETS_DIR"
  for name in $(plan secrets); do
    case "$name" in *.version) continue ;; esac
    version=""
    if plan secrets | grep -qxF "$name.version"; then version="$SECRETS_DIR/.$name.version.new"; fi
    read_secret "$name" ${version:+"$version"} > "$SECRETS_DIR/.$name.new" || die "can't read secret $name"
    [ -s "$SECRETS_DIR/.$name.new" ] || die "secret $name is empty"
    [ -z "$version" ] || grep -qx '[1-9][0-9]*' "$version" || die "secret $name's version number isn't one"
    chmod 444 "$SECRETS_DIR/.$name.new"
    mv -f "$SECRETS_DIR/.$name.new" "$SECRETS_DIR/$name"
    if [ -n "$version" ]; then
      chmod 444 "$version"
      mv -f "$version" "$SECRETS_DIR/$name.version"
    fi
  done
  say "wrote $(plan secrets | grep -c .) secrets to $SECRETS_DIR"

  # 4. No container may reach the metadata endpoint (ADR 0013).
  compose up --no-start --no-recreate >/dev/null 2>&1 || die "can't create the project's networks"
  for net in $(plan networks); do
    if connects "$net" "$METADATA_HOST" "$METADATA_PORT"; then
      die "a container on $net reaches $METADATA_HOST:$METADATA_PORT: the firewall rule (ADR 0013) is missing; nothing deployed"
    fi
  done
  say "no container reaches $METADATA_HOST:$METADATA_PORT"

  # 4a. Nor port 443, but from the release's ways out (ADR 0021, "Egress").
  #     Only once the VM's own rules say so: they go in by hand, after the
  #     release that brings the ways out, and come out before a rollback past
  #     it, so whether they're there is the VM's to say, not this version's.
  #     The ways out come first: a check that can't connect from anywhere
  #     would find every network closed.
  if grep -qxF -- "$EGRESS_RULE" "$FIREWALL_RULES" 2>/dev/null; then
    ways_out="$(plan ways_out)"
    [ -n "$ways_out" ] ||
      die "this release has no way out that the VM's egress rules know: its front door and its feeds would reach nothing. Take those rules out first (deploy/README.md, \"The egress rules\"); nothing deployed"
    for net in $ways_out; do
      connects "$net" "$EGRESS_HOST" "$EGRESS_PORT" ||
        die "a container on $net, a way out, can't reach $EGRESS_HOST:$EGRESS_PORT; nothing deployed"
    done
    for net in $(plan networks); do
      if printf '%s\n' "$ways_out" | grep -qxF "$net"; then continue; fi
      if connects "$net" "$EGRESS_HOST" "$EGRESS_PORT"; then
        die "a container on $net reaches $EGRESS_HOST:$EGRESS_PORT: the egress rules (ADR 0021) don't hold; nothing deployed"
      fi
    done
    say "port 443: in reach from the release's ways out alone ($(printf '%s' "$ways_out" | tr '\n' ' '))"
  else
    say "the VM's egress rules aren't in, so what reaches port 443 isn't checked (deploy/README.md, \"The egress rules\")"
  fi

  # 4b. A rollback first asks the older release's runner which migrations it
  #     lacks: the older code will run against them (ADR 0011, #93).
  if [ "${SKIP_MIGRATIONS:-}" = rollback ] && has_step migrate; then
    compose --profile deploy run --rm -T --no-deps migrate ahead /migrations > "$WORK/ahead" ||
      die "can't ask the older release's runner which migrations it lacks; nothing rolled back"
    if [ -s "$WORK/ahead" ]; then
      say "the schema is ahead of this release by: $(tr '\n' ' ' < "$WORK/ahead")"
      [ "${ACCEPT_NEWER_SCHEMA:-no}" = yes ] ||
        refuse "not rolled back: its older code would run against those migrations. If it can, run: deployer.sh rollback --accept-newer-schema"
      say "rolling back anyway (--accept-newer-schema); the schema stays ahead"
    fi
  fi

  # 5. Keycloak's version against its schema's (ADR 0004, ADR 0011): an
  #    upgrade backs up the schema first (#206); an older Keycloak can't run
  #    on a newer schema, so the running one is kept.
  keycloak_changed=no keycloak_backup=no
  if has_service keycloak && has_step keycloak-owner; then
    new="$(image_of keycloak "$RECORD/deploying")"
    old="$(image_of keycloak "$WORK/running")"
    if [ "$new" != "$old" ]; then
      want="$(docker image inspect "$new" --format '{{index .Config.Labels "org.opencontainers.image.version"}}')"
      [ -n "$want" ] || die "Keycloak's image has no version label; nothing deployed: $new"
      have="$(compose --profile deploy run --rm -T --no-deps migrate keycloak-version)" ||
        die "can't read the version Keycloak's schema records; nothing deployed"
      have="$(printf '%s\n' "$have" | tail -1)"
      if [ "$have" = none ] || [ "$have" = "$want" ]; then
        keycloak_changed=yes
      elif newer "$want" "$have" && [ "${SKIP_MIGRATIONS:-}" != repair ]; then
        say "Keycloak $have to $want: its schema is backed up first, after the migrations, then the owner run"
        keycloak_changed=yes keycloak_backup=yes
        has_step migrate || die "the record has no migrate step, which backs up Keycloak's schema; nothing deployed"
      elif [ -n "$old" ]; then
        # A repair restores what ran; an upgrade waits for a deploy.
        if newer "$want" "$have"; then
          say "Keycloak $want is newer than its schema, at $have, and a repair restores only what ran: keeping Keycloak and keycloak-config as they run; a deploy of the record upgrades it"
        else
          say "Keycloak $want is older than its schema, at $have: keeping Keycloak and keycloak-config as they run (Keycloak can't go back to an older version; going back means restoring the pre-upgrade backup, deploy/README.md)"
        fi
        grep -v '^keycloak \|^keycloak-config ' "$RECORD/images" > "$RECORD/deploying"
        grep '^keycloak \|^keycloak-config ' "$WORK/running" > "$WORK/kept"
        cat "$WORK/kept" >> "$RECORD/deploying"
        while read -r name ref; do
          "$RELEASE_TOOLS/verify.sh" "$PUBLIC_KEY" "$ref" >/dev/null 2>"$WORK/err" ||
            die "the running $name doesn't verify, so it can't be kept: $(tail -1 "$WORK/err")"
        done < "$WORK/kept"
        render "$RECORD/deploying"
      else
        die "Keycloak's schema is at $have and the record has $want, with no Keycloak running to keep: Keycloak can't go back to an older version"
      fi
    fi
  fi

  # 6. In order: migrations, Keycloak, its realm, then every other service.
  if has_step migrate && [ "${SKIP_MIGRATIONS:-}" = rollback ]; then
    say "migrations: not run by a rollback, and not undone; the schema stays ahead (ADR 0003)"
  elif has_step migrate && [ "${SKIP_MIGRATIONS:-}" = repair ]; then
    say "migrations: not run by a repair; the running release's are already applied"
  elif has_step migrate; then
    say "migrations"
    compose --profile deploy run --rm -T --no-deps migrate || die "the migrations failed; services left as they were"
  fi
  # The pre-upgrade backup (ADR 0004, #206), after the migrations, which
  # make its procedure, and before anything touches Keycloak. The runner
  # waits for it, up to 10 minutes, and checks it; a failure stops here.
  if [ "$keycloak_backup" = yes ]; then
    say "backing up Keycloak's schema before its upgrade"
    compose --profile deploy run --rm -T --no-deps migrate pre-upgrade-backup ||
      die "the backup of Keycloak's schema failed, so no owner run: Keycloak is left as it runs, the services as they were. The next run tries again"
  fi
  if [ "$keycloak_changed" = yes ]; then
    say "Keycloak's owner run"
    compose stop keycloak >/dev/null 2>&1 || true
    compose --profile deploy run --rm -T --no-deps keycloak-owner || die "Keycloak's owner run failed"
    compose up -d --no-deps --wait --wait-timeout 600 keycloak || die "Keycloak didn't become ready"
  fi
  # Keycloak up before its realm: a repair after a reboot finds it stopped.
  if [ "$keycloak_changed" != yes ] && has_service keycloak; then
    compose up -d --no-deps --wait --wait-timeout 600 keycloak || die "Keycloak didn't become ready"
  fi
  if has_step keycloak-config; then
    say "the realm"
    compose --profile deploy run --rm -T --no-deps keycloak-config || die "keycloak-config failed"
  fi
  for step in $(plan steps); do
    case "$step" in migrate|keycloak-owner|keycloak-config) ;; *)
      say "step $step"
      compose --profile deploy run --rm -T --no-deps "$step" || die "step $step failed" ;;
    esac
  done
  for service in $(plan services); do
    compose up -d --no-deps --wait --wait-timeout 600 "$service" || die "$service didn't become ready"
  done
  compose up -d --no-recreate --remove-orphans >/dev/null

  # The record now running, and the one before it, for rollback.
  if [ -n "$previous" ] && [ "$previous" != "$record" ]; then echo "$previous" > "$STATE_DIR/previous"; fi
  echo "$record" > "$STATE_DIR/current"
  keep_current="$digest"; keep_previous="$(sed 's/.*@sha256://' "$STATE_DIR/previous" 2>/dev/null || true)"
  for d in "$STATE_DIR"/records/*; do
    case "${d##*/}" in "$keep_current"|"$keep_previous") ;; *) rm -rf "${d:?}" ;; esac
  done
  # A rollback's deployer files, only now that its record runs (#260). No
  # timer run tries a rollback again: one that stopped, refused at its
  # schema check or failed partway, leaves the newer record running, and
  # every later run finds it up to date. Files installed before the stop
  # would stay the older release's under it.
  if [ "${SKIP_MIGRATIONS:-}" = rollback ]; then install_self; fi
  say "running $record (commit $(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["commit"])' "$RECORD/files/release.json"))"
}

# What the running release lacks, if anything: a secret file, or a running
# service. After a reboot /run is empty, so SECRETS_DIR is too, and Docker
# can't restart a service whose secret is gone.
needs_repair() {
  RECORD="$STATE_DIR/records/${1##*@sha256:}"
  if [ ! -f "$RECORD/plan.json" ] || [ ! -f "$RECORD/resolved.json" ]; then echo " its rendered files"; return; fi
  running="$(compose ps --status running --services 2>/dev/null || true)"
  for name in $(plan secrets); do [ -s "$SECRETS_DIR/$name" ] || printf ' secret %s' "$name"; done
  for service in $(plan services); do printf '%s\n' "$running" | grep -qx "$service" || printf ' service %s' "$service"; done
}

case "${1:-update}" in
  update)
    digest="$(crane digest "$REGISTRY/namuroh-release:main")" || die "can't read $REGISTRY/namuroh-release:main"
    record="$REGISTRY/namuroh-release@$digest"
    current="$(running_record)"
    if [ -n "$current" ] && { [ "$record" = "$current" ] ||
        [ "$record" = "$(cat "$STATE_DIR/rolled-back-from" 2>/dev/null || true)" ]; }; then
      missing="$(needs_repair "$current")"
      if [ -n "$missing" ]; then
        say "repairing the running release, $current, which lacks:$missing"
        SKIP_MIGRATIONS=repair deploy "$current"
      elif [ "$record" = "$current" ]; then
        say "up to date: $record"
      else
        say "holding after a rollback: main is still $record, the release rolled back from"
      fi
      exit 0
    fi
    deploy "$record"
    rm -f "$STATE_DIR/rolled-back-from" ;;
  deploy)
    [ $# -eq 2 ] || die "usage: deployer.sh deploy REF"
    case "$2" in "$REGISTRY/namuroh-release:"*|"$REGISTRY/namuroh-release@sha256:"*) ;; *) die "not a release record: $2" ;; esac
    digest="$(crane digest "$2")" || die "can't read $2"
    deploy "$REGISTRY/namuroh-release@$digest"
    rm -f "$STATE_DIR/rolled-back-from" ;;
  rollback)
    case "${2:-}" in
      "") ;;
      --accept-newer-schema) ACCEPT_NEWER_SCHEMA=yes ;;
      *) die "usage: deployer.sh rollback [--accept-newer-schema]" ;;
    esac
    previous="$(cat "$STATE_DIR/previous" 2>/dev/null)" || die "no earlier release to go back to"
    from="$(running_record)"
    SKIP_MIGRATIONS=rollback deploy "$previous"
    echo "$from" > "$STATE_DIR/rolled-back-from" ;;
  *)
    die "usage: deployer.sh [update | deploy REF | rollback [--accept-newer-schema]]" ;;
esac
