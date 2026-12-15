#!/bin/sh
# Installs or updates the deployer on production's VM (ADR 0011, #126): sends
# the deployer, the release tools it uses, its systemd units and the release
# key's public half, from this checkout, then runs
# infra/host/install-deployer.sh there as root.
#
#   VAULT_ID=<vault_id> OCI_REGION=us-sanjose-1 COMPARTMENT_ID=<compartment_id> REGISTRY_USER=<account> \
#     DB_DSN='(description=...)' infra/client/send-deployer.sh
#
# The settings are install-deployer.sh's. Each one left unset keeps the
# value already on the VM, so a re-run after a change to the deployer needs
# none. None is a secret, so they travel on the command line.
#
# It reaches the VM as `ssh namuroh` (infra/README.md, "Admin access"). For
# break-glass access, set NAMUROH_SSH_HOSTNAME to the VM's public IP;
# HostKeyAlias keeps the host key check working.
set -eu

here=$(cd "$(dirname "$0")" && pwd -P)
root=$(cd "$here/../.." && pwd -P)
host=${NAMUROH_SSH:-namuroh}
files="infra/host/install-deployer.sh deploy/cosign.pub
deploy/deployer/deployer.sh deploy/deployer/plan.py deploy/deployer/backup-age.sh
deploy/deployer/drill.sh deploy/deployer/drill.py
deploy/deployer/keepalive.sh deploy/deployer/keepalive.py
deploy/deployer/namuroh-deployer.service deploy/deployer/namuroh-deployer.timer
deploy/deployer/namuroh-backup-check.service deploy/deployer/namuroh-backup-check.timer
deploy/deployer/namuroh-drill.service deploy/deployer/namuroh-drill.timer
deploy/deployer/namuroh-keepalive.service deploy/deployer/namuroh-keepalive.timer
tools/release/verify.sh tools/release/cosign.sh tools/release/crane.sh"

# shellcheck disable=SC2029 # callers build their commands on this Mac on purpose
vm() {
  if [ -n "${NAMUROH_SSH_HOSTNAME:-}" ]; then
    ssh -o "HostName=$NAMUROH_SSH_HOSTNAME" "$host" "$@"
  else
    ssh "$host" "$@"
  fi
}

# Production runs what a commit holds, never an uncommitted edit.
# shellcheck disable=SC2086 # the list is words
if [ -n "$(git -C "$root" status --porcelain -- $files)" ]; then
  echo "send-deployer.sh: the deployer's files have uncommitted changes" >&2
  exit 1
fi
echo "sending the deployer from $(git -C "$root" rev-parse --short HEAD) ($(git -C "$root" rev-parse --abbrev-ref HEAD))"

# A value, quoted for the VM's shell.
shq() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }
settings=""
for name in VAULT_ID OCI_REGION COMPARTMENT_ID REGISTRY_USER DB_DSN SITE_HOST AUTH_HOST BACKUP_BUCKET_URI DRILL_COMPARTMENT_ID PUBLIC_IP; do
  eval "value=\${$name:-}"
  if [ -n "$value" ]; then settings="$settings $name=$(shq "$value")"; fi
done

# On the VM, as root: unpacked into a new folder, installed, then removed.
# ustar, with no extended attributes: plain files that GNU tar reads with no
# warnings about macOS's own headers.
# shellcheck disable=SC2016 # expanded on the VM, not here
remote='set -e; d=$(mktemp -d); trap "rm -rf \"\$d\"" EXIT; tar -xf - --no-same-owner -C "$d"; bash "$d/infra/host/install-deployer.sh" "$d"'
# shellcheck disable=SC2086 # the list is words
COPYFILE_DISABLE=1 tar --format=ustar --no-xattrs -cf - -C "$root" $files |
  vm "sudo env$settings bash -c $(shq "$remote")"
