#!/bin/bash
# Installs the deployer on production's VM (ADR 0011, #92, #126): its code in
# /opt/namuroh, the release key's public half, its two settings files, and
# its timer. Run as root by infra/client/send-deployer.sh, which sends the
# repository's files in SRC.
#
# Since #233 each release record carries the deployer's own files
# (deploy/deployer/files.txt), and the deployer installs them itself. This
# script is still the only way to install what a release never may: the
# release key, the settings, launch.sh and the deployer's own unit and
# timer; and the first install, a rebuilt VM's, or an emergency's
# (deploy/README.md, "The deployer's own files"). The code goes where the
# deployer's own installs put it: a version in /opt/namuroh-deployer/versions,
# named by its files' digest, with /opt/namuroh a link to it, switched by
# one rename.
#
#   install-deployer.sh SRC
#
# Settings, from the environment. None is a secret: the deployer reads those
# from Vault, and nothing here takes or writes one.
#   VAULT_ID       the vault's OCID, the stack's output vault_id
#   OCI_REGION     the vault's region, the stack's region
#   COMPARTMENT_ID the namuroh compartment, the stack's output compartment_id,
#                  where the deployer posts its heartbeat (ADR 0015)
#   REGISTRY_USER  the GitHub account whose token is Vault's
#                  deployer-registry-token
#   DB_DSN         the database's TLS descriptor, (description=...)
#   SITE_HOST      the site's name, namuroh.com unless set
#   AUTH_HOST      Keycloak's name, auth.namuroh.com unless set
#   BACKUP_BUCKET_URI  the backup bucket, the stack's output backup_bucket_uri
#                  (ADR 0009): for the migrations, and the backups' check
#   DRILL_COMPARTMENT_ID  the restore drill's compartment, the stack's output
#                  drill_compartment_id (ADR 0009, #51)
#   PUBLIC_IP      this VM's reserved address, the stack's output public_ip:
#                  the only one the drill's database admits
# Each one left unset keeps the value already installed, so a re-run after a
# change to the deployer needs none of them.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "install-deployer.sh: run as root (sudo)" >&2; exit 1; }
[ $# -eq 1 ] || { echo "usage: install-deployer.sh SRC" >&2; exit 2; }
src=$1

REGISTRY=ghcr.io/mk-imagine
OPT=/opt/namuroh
ETC=/etc/namuroh
DEPLOYER_ENV=$ETC/deployer.env
SETTINGS_FILE=$ETC/settings.env
PUBLIC_KEY=$ETC/cosign.pub
# On the boot volume, not the data volume: it records what this VM deployed.
# A rebuilt VM starts without it, so its first run deploys the newest release
# whole, secrets included, as the timer means it to (ADR 0011).
STATE_DIR=/var/lib/namuroh-deployer
# On the data volume: what it records about the database and its backups,
# which outlives the VM, so a rebuild doesn't restart the drill's age (#165).
# Only install-deployer.sh makes it, once the volume is mounted, so a run
# that finds it missing knows the volume isn't (its fstab entry is nofail).
DATA_MOUNT=/data
DATA_STATE_DIR=$DATA_MOUNT/namuroh-deployer
# In memory (ADR 0013).
SECRETS_DIR=/run/namuroh/secrets
# What the deployer runs: the files deploy/deployer/files.txt lists, by
# their paths in the repository, packed by tools/release/deployer-files.sh
# as a release record packs them, so the same commit makes the same
# version. It finds the release tools at ../../tools/release from itself
# (RELEASE_TOOLS), so the layout stays the repository's.
VERSIONS_DIR=/opt/namuroh-deployer/versions
# Installed by hand only (#233): what runs the deployer, and falls back.
LAUNCHER=/opt/namuroh-deployer/launch.sh
OWN_UNITS="namuroh-deployer.service namuroh-deployer.timer"

die() { echo "install-deployer.sh: $*" >&2; exit 1; }

echo "== prerequisites"
for f in deploy/cosign.pub deploy/deployer/files.txt deploy/deployer/launch.sh tools/release/deployer-files.sh \
  $(for u in $OWN_UNITS; do echo "deploy/deployer/$u"; done); do
  [ -f "$src/$f" ] || die "$f isn't in $src"
done
grep -q '^-----BEGIN PUBLIC KEY-----$' "$src/deploy/cosign.pub" || die "deploy/cosign.pub isn't a public key"
for c in docker python3 flock base64 tar sha256sum; do command -v "$c" >/dev/null || die "no $c"; done
systemctl is-active --quiet docker.service || die "Docker isn't running: run docker.sh first"
systemctl is-active --quiet namuroh-metadata-block.service ||
  die "namuroh-metadata-block.service isn't active: run metadata-block.sh first"
mountpoint -q "$DATA_MOUNT" || die "nothing is mounted at $DATA_MOUNT: run data-volume.sh first"
echo "ok"

echo "== settings"
# The value installed already, from a NAME=value line; nothing on a first
# install.
installed() { if [ -f "$2" ]; then sed -n "s/^$1=//p" "$2" | tail -1; fi; }
VAULT_ID=${VAULT_ID:-$(installed VAULT_ID "$DEPLOYER_ENV")}
OCI_REGION=${OCI_REGION:-$(installed OCI_REGION "$DEPLOYER_ENV")}
COMPARTMENT_ID=${COMPARTMENT_ID:-$(installed COMPARTMENT_ID "$DEPLOYER_ENV")}
REGISTRY_USER=${REGISTRY_USER:-$(installed REGISTRY_USER "$DEPLOYER_ENV")}
DB_DSN=${DB_DSN:-$(installed DB_DSN "$SETTINGS_FILE")}
SITE_HOST=${SITE_HOST:-$(installed SITE_HOST "$SETTINGS_FILE")}
SITE_HOST=${SITE_HOST:-namuroh.com}
AUTH_HOST=${AUTH_HOST:-$(installed AUTH_HOST "$SETTINGS_FILE")}
AUTH_HOST=${AUTH_HOST:-auth.namuroh.com}
BACKUP_BUCKET_URI=${BACKUP_BUCKET_URI:-$(installed BACKUP_BUCKET_URI "$SETTINGS_FILE")}
DRILL_COMPARTMENT_ID=${DRILL_COMPARTMENT_ID:-$(installed DRILL_COMPARTMENT_ID "$DEPLOYER_ENV")}
PUBLIC_IP=${PUBLIC_IP:-$(installed PUBLIC_IP "$DEPLOYER_ENV")}
# Strict shapes: deployer.env is read by sh, and settings.env by Docker, one
# value a line, taken literally.
host_re='^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$'
[[ $VAULT_ID =~ ^ocid1\.vault\.oc[0-9]+\.[a-z0-9.-]+$ ]] || die "set VAULT_ID to the vault's OCID (ocid1.vault.oc1...): '$VAULT_ID'"
[[ $OCI_REGION =~ ^[a-z]+(-[a-z]+)+-[0-9]+$ ]] || die "set OCI_REGION to a region, such as us-sanjose-1: '$OCI_REGION'"
[[ $COMPARTMENT_ID =~ ^ocid1\.compartment\.oc[0-9]+\.[a-z0-9.-]+$ ]] || die "set COMPARTMENT_ID to the stack's compartment_id (ocid1.compartment.oc1...): '$COMPARTMENT_ID'"
[[ $DRILL_COMPARTMENT_ID =~ ^ocid1\.compartment\.oc[0-9]+\.[a-z0-9.-]+$ ]] || die "set DRILL_COMPARTMENT_ID to the stack's drill_compartment_id (ocid1.compartment.oc1...): '$DRILL_COMPARTMENT_ID'"
[[ $PUBLIC_IP =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || die "set PUBLIC_IP to the stack's public_ip: '$PUBLIC_IP'"
[[ $REGISTRY_USER =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,37}[A-Za-z0-9])?$ ]] || die "set REGISTRY_USER to a GitHub account: '$REGISTRY_USER'"
[[ $SITE_HOST =~ $host_re ]] || die "SITE_HOST isn't a host name: '$SITE_HOST'"
[[ $AUTH_HOST =~ $host_re ]] || die "AUTH_HOST isn't a host name: '$AUTH_HOST'"
[[ $BACKUP_BUCKET_URI =~ ^https://objectstorage\.[a-z0-9-]+\.oraclecloud\.com/n/[a-z0-9]+/b/[A-Za-z0-9._-]+/o/$ ]] ||
  die "set BACKUP_BUCKET_URI to the stack's output backup_bucket_uri (https://objectstorage...oraclecloud.com/n/.../b/.../o/): '$BACKUP_BUCKET_URI'"
# The descriptor the console shows for TLS (ADR 0001): one line, TCPS.
dsn=${DB_DSN,,}
tcps_re='\(protocol *= *tcps\)'
[[ $dsn == "(description"*")" && $dsn =~ $tcps_re && $DB_DSN != *[[:cntrl:]]* ]] ||
  die "set DB_DSN to the database's TLS descriptor, (description=...(protocol=tcps)...)"

umask 022
install -d -m 755 "$ETC"
install -d -m 700 "$STATE_DIR" "$DATA_STATE_DIR"

# put PATH MODE: writes stdin to PATH if it differs, by rename, so a reader
# never sees half a file.
put() {
  local tmp
  tmp=$(mktemp "$1.XXXXXX")
  cat >"$tmp"
  chmod "$2" "$tmp"
  if cmp -s "$tmp" "$1"; then rm -f "$tmp"; echo "unchanged: $1"; return; fi
  mv -f "$tmp" "$1"
  echo "wrote $1"
}

echo "== waiting for any running deploy"
# Nothing changes under a deploy: the timer stops, and the deployer's own
# lock is taken, so a deploy already running finishes first. However this
# ends, a timer that ran before runs again, without the lock held.
timer_was=inactive
if systemctl is-active --quiet namuroh-deployer.timer; then timer_was=active; fi
stage=""
cleanup() {
  [ -z "$stage" ] || rm -rf "$stage"
  exec 9>&-
  if [ "$timer_was" = active ]; then systemctl start namuroh-deployer.timer || true; fi
}
trap cleanup EXIT
systemctl stop namuroh-deployer.timer 2>/dev/null || true
exec 9>"$STATE_DIR/lock"
flock 9
echo "ok"

echo "== the deployer, in $OPT"
install -d -m 755 "${VERSIONS_DIR%/*}" "$VERSIONS_DIR"
install -d -m 700 "$STATE_DIR/self"
stage=$(mktemp -d "$VERSIONS_DIR/.new.XXXXXX")
version=$(sh "$src/tools/release/deployer-files.sh" pack "$src" "$stage") || die "the deployer's files don't pack"
chown -R root:root "$stage"
chmod 755 "$stage"
was=$(readlink -f "$OPT" 2>/dev/null || true)
if [ -L "$OPT" ] && [ "${was##*/}" = "$version" ]; then
  rm -rf "$stage"
  echo "unchanged: $OPT, version $version"
else
  rm -rf "${VERSIONS_DIR:?}/$version"
  mv "$stage" "$VERSIONS_DIR/$version"
  ln -sfn "$VERSIONS_DIR/$version" "$OPT.new"
  if [ -L "$OPT" ]; then
    # Whole, by one rename: never a mix of old and new files. The version
    # before stays, for launch.sh to fall back to.
    echo "${was##*/}" > "$STATE_DIR/self/previous"
    mv -T "$OPT.new" "$OPT"
  else
    # The layout before #233, a folder: two renames, under the lock.
    if [ -d "$OPT" ]; then mv "$OPT" "$OPT.old"; fi
    mv -T "$OPT.new" "$OPT"
    rm -rf "$OPT.old"
  fi
  echo "wrote $OPT: version $version"
fi
# Installed by hand, so deliberate: not on trial, and not refused.
rm -f "$STATE_DIR/self/trial"
if [ -f "$STATE_DIR/self/bad" ]; then
  grep -vxF "$version" "$STATE_DIR/self/bad" > "$STATE_DIR/self/bad.new" || true
  mv -f "$STATE_DIR/self/bad.new" "$STATE_DIR/self/bad"
fi
put "$LAUNCHER" 755 <"$src/deploy/deployer/launch.sh"
put "$PUBLIC_KEY" 644 <"$src/deploy/cosign.pub"
echo "the release key: sha256 $(sha256sum "$PUBLIC_KEY" | cut -d' ' -f1)"

echo "== its settings, root-only"
put "$DEPLOYER_ENV" 600 <<EOF
# namuroh's deployer (deploy/README.md, Settings). Written by
# infra/host/install-deployer.sh; run it again to change a value. No secrets:
# the deployer reads them from Vault.
REGISTRY=$REGISTRY
PUBLIC_KEY=$PUBLIC_KEY
INSTALL_LINK=$OPT
VERSIONS_DIR=$VERSIONS_DIR
STATE_DIR=$STATE_DIR
DATA_STATE_DIR=$DATA_STATE_DIR
SECRETS_DIR=$SECRETS_DIR
SETTINGS_FILE=$SETTINGS_FILE
SECRET_SOURCE=vault
VAULT_ID=$VAULT_ID
OCI_REGION=$OCI_REGION
COMPARTMENT_ID=$COMPARTMENT_ID
REGISTRY_USER=$REGISTRY_USER
DRILL_COMPARTMENT_ID=$DRILL_COMPARTMENT_ID
PUBLIC_IP=$PUBLIC_IP
EOF
put "$SETTINGS_FILE" 600 <<EOF
# Production's settings for its compose file (deploy/README.md), in Docker's
# --env-file format: NAME=value, taken literally. Written by
# infra/host/install-deployer.sh. No secrets: they go in Vault.
SITE_HOST=$SITE_HOST
AUTH_HOST=$AUTH_HOST
BACKUP_BUCKET_URI=$BACKUP_BUCKET_URI
DB_DSN=$DB_DSN
EOF
# The deployer reads it as sh does.
# shellcheck disable=SC2016 # $1 is the inner shell's
env -i sh -c 'set -a; . "$1"' sh "$DEPLOYER_ENV" || die "$DEPLOYER_ENV doesn't read as sh"

echo "== its timer"
# Its own unit and timer from SRC; the release's units from the version.
for u in $OWN_UNITS; do
  put "/etc/systemd/system/$u" 644 <"$src/deploy/deployer/$u"
done
for f in "$OPT"/deploy/deployer/*.service "$OPT"/deploy/deployer/*.timer; do
  put "/etc/systemd/system/${f##*/}" 644 <"$f"
done
systemctl daemon-reload
# The service has no [Install] section: the timer starts it. Starting the
# timer runs the deployer at once (its OnBootSec= has passed), then every
# five minutes after each run. The lock goes first, or that run would find
# it taken.
exec 9>&-
systemctl enable --quiet namuroh-deployer.timer
systemctl start namuroh-deployer.timer
# The backups' outside check, hourly (ADR 0009, #50).
systemctl enable --quiet namuroh-backup-check.timer
systemctl start namuroh-backup-check.timer
# The restore drill, monthly (ADR 0009, #51). Its age counts from now until
# its first pass, so a drill that never passes alerts in 35 days; a later
# run of this script, or a rebuilt VM's install, keeps the first install's
# time. Both times are on the data volume (#165). An install from before
# kept them in STATE_DIR: they move, under the drill's lock, so a drill
# running the old code finishes and records first. Where both places hold
# one, the later pass and the earlier install win.
exec 7>"$STATE_DIR/drill.lock"
flock 7
for f in drill-passed drill-installed; do
  [ -f "$STATE_DIR/$f" ] || continue
  old=$(cat "$STATE_DIR/$f") new=$(cat "$DATA_STATE_DIR/$f" 2>/dev/null || true)
  if [[ $old =~ ^[0-9]+$ ]] && { ! [[ $new =~ ^[0-9]+$ ]] ||
      { [ "$f" = drill-passed ] && [ "$old" -gt "$new" ]; } ||
      { [ "$f" = drill-installed ] && [ "$old" -lt "$new" ]; }; }; then
    echo "$old" | put "$DATA_STATE_DIR/$f" 644
  fi
  rm -f "$STATE_DIR/$f"
  echo "moved $STATE_DIR/$f to $DATA_STATE_DIR"
done
[ -s "$DATA_STATE_DIR/drill-installed" ] || date -u +%s > "$DATA_STATE_DIR/drill-installed"
exec 7>&-
systemctl enable --quiet namuroh-drill.timer
systemctl start namuroh-drill.timer
# The database's keep-alive, daily (ADR 0001, #90). Its age counts from now
# until its first pass, as the drill's does.
[ -s "$STATE_DIR/keepalive-installed" ] || date -u +%s > "$STATE_DIR/keepalive-installed"
systemctl enable --quiet namuroh-keepalive.timer
systemctl start namuroh-keepalive.timer
systemctl list-timers --no-pager namuroh-deployer.timer namuroh-backup-check.timer namuroh-drill.timer namuroh-keepalive.timer
echo "== done: follow its runs with journalctl -u namuroh-deployer -f"
