#!/bin/bash
# Docker on production's VM (ADR 0013, #126): rootful, from Docker's apt
# repository, with Compose. Its data, and containerd's, on the data volume.
# Idempotent: safe to re-run, also where Docker is already installed (the
# firewall spike installed it, 2026-12-14). Docker restarts only when its
# settings change. Run as root, after data-volume.sh and metadata-block.sh:
#   ssh namuroh 'sudo bash -s' < infra/host/docker.sh
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "docker.sh: run as root (sudo)" >&2; exit 1; }

# Docker's major version. Its patch releases come with base.sh's upgrades; a
# new major waits for a re-run with DOCKER_MAJOR set, after reading its
# release notes: 29 moved images out of Docker's data-root, for one.
DOCKER_MAJOR=${DOCKER_MAJOR:-29}
DATA_MOUNT=/data
# Docker's release key, by the fingerprint in Docker's install guide.
DOCKER_KEY_FPR=9DC858229FC7DD38854AE2D88D81803C0EBFCD88
DOCKER_KEY=/etc/apt/keyrings/docker.asc
PACKAGES="docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin"

die() { echo "docker.sh: $*" >&2; exit 1; }
export DEBIAN_FRONTEND=noninteractive
# stdin from /dev/null: this script itself arrives on stdin.
apt_get() { apt-get -q -y -o Dpkg::Options::=--force-confold "$@" </dev/null; }
installed() { [ "$(dpkg-query -W -f '${db:Status-Status}' "$1" 2>/dev/null)" = installed ]; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# put PATH MODE: writes stdin to PATH if it differs; fails if it doesn't.
put() {
  local tmp
  tmp=$(mktemp "$1.XXXXXX")
  cat >"$tmp"
  chmod "$2" "$tmp"
  if cmp -s "$tmp" "$1"; then rm -f "$tmp"; return 1; fi
  mv -f "$tmp" "$1"
  echo "wrote $1"
}

mountpoint -q "$DATA_MOUNT" || die "nothing is mounted at $DATA_MOUNT: run data-volume.sh first"
# Docker must never start without the rules, not even once.
systemctl is-enabled --quiet namuroh-metadata-block.service ||
  die "namuroh-metadata-block.service isn't enabled: run metadata-block.sh first"

echo "== packages that conflict with Docker's"
# Docker's install guide lists these: Ubuntu's own builds of the same tools.
conflicts=()
for p in docker.io docker-doc docker-compose docker-compose-v2 podman-docker containerd runc; do
  if installed "$p"; then conflicts+=("$p"); fi
done
if [ "${#conflicts[@]}" -gt 0 ]; then apt_get purge "${conflicts[@]}"; else echo "none"; fi

echo "== Docker's apt repository"
need=()
command -v curl >/dev/null || need+=(curl ca-certificates)
command -v gpg >/dev/null || need+=(gpg)
if [ "${#need[@]}" -gt 0 ]; then
  apt_get update
  apt_get install --no-install-recommends "${need[@]}"
fi
# The primary key's fingerprint, when FILE holds exactly one key.
fingerprint() {
  install -d -m 700 "$work/gnupg"
  GNUPGHOME="$work/gnupg" gpg --batch --quiet --show-keys --with-colons "$1" 2>/dev/null |
    awk -F: '$1 == "pub" { n++; want = 1; next } want && $1 == "fpr" { fpr = $10; want = 0 }
             END { if (n == 1) print fpr }'
}
install -d -m 755 /etc/apt/keyrings
if [ "$(fingerprint "$DOCKER_KEY" || true)" != "$DOCKER_KEY_FPR" ]; then
  curl -fsSL --proto '=https' https://download.docker.com/linux/ubuntu/gpg -o "$work/docker.asc"
  [ "$(fingerprint "$work/docker.asc" || true)" = "$DOCKER_KEY_FPR" ] ||
    die "the key at download.docker.com isn't $DOCKER_KEY_FPR"
  install -m 644 "$work/docker.asc" "$DOCKER_KEY"
  echo "wrote $DOCKER_KEY"
fi
# shellcheck source=/dev/null
. /etc/os-release
codename=${UBUNTU_CODENAME:-$VERSION_CODENAME}
put /etc/apt/sources.list.d/docker.sources 644 <<EOF || true
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $codename
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: $DOCKER_KEY
EOF
# The same repository in the older one-line format would clash with it.
if grep -qs 'download\.docker\.com' /etc/apt/sources.list.d/docker.list; then
  rm -f /etc/apt/sources.list.d/docker.list
  echo "removed /etc/apt/sources.list.d/docker.list"
fi
# 990: the pinned major wins over a newer one, but never downgrades.
put /etc/apt/preferences.d/namuroh-docker 644 <<EOF || true
# Written by infra/host/docker.sh: Docker $DOCKER_MAJOR, never a newer major
# by itself. A new major is a re-run with DOCKER_MAJOR set.
Package: docker-ce docker-ce-cli docker-ce-rootless-extras
Pin: version 5:$DOCKER_MAJOR.*
Pin-Priority: 990
EOF

echo "== settings, before any first start"
# Written before the packages, so a first install starts Docker and
# containerd on the data volume, never on the boot volume.
restart=no
install -d -m 755 /etc/docker /etc/containerd
command -v python3 >/dev/null || die "no python3"
# daemon.json: these keys set, any others kept.
#  - data-root: volumes, containers and their logs on the data volume.
#  - firewall-backend: iptables, stated. Its nftables backend has no
#    DOCKER-USER chain, which the metadata rule needs (ADR 0013).
#  - the containerd image store, stated: Docker 29's default for a fresh
#    install, so a leftover folder can't switch it back.
#  - logs: json-file, rotated at 10 MB, 5 files a container.
result=$(python3 -I - /etc/docker/daemon.json "$DATA_MOUNT/docker" <<'PY'
import json, os, sys
path, root = sys.argv[1], sys.argv[2]
try:
    with open(path) as f:
        old = json.load(f)
except FileNotFoundError:
    old = {}
new = dict(old)
new.update({
    "data-root": root,
    "firewall-backend": "iptables",
    "log-driver": "json-file",
    "log-opts": {"max-size": "10m", "max-file": "5"},
})
new["features"] = {**old.get("features", {}), "containerd-snapshotter": True}
if new == old:
    print("unchanged")
    sys.exit()
with open(path + ".new", "w") as f:
    json.dump(new, f, indent=2)
    f.write("\n")
os.chmod(path + ".new", 0o644)
os.replace(path + ".new", path)
print("changed")
PY
)
if [ "$result" = changed ]; then echo "wrote /etc/docker/daemon.json"; restart=yes; fi
# containerd's own settings: the package's (its CRI plugin off: Docker doesn't
# use it), with its data on the data volume. Under the containerd image store,
# images and container layers live in containerd's root, which data-root
# doesn't move. The package's file is a conffile; --force-confold keeps this
# one through upgrades.
if put /etc/containerd/config.toml 644 <<EOF; then restart=yes; fi
# Written by infra/host/docker.sh: containerd.io's own settings, with
# containerd's data on the data volume.
disabled_plugins = ["cri"]
root = "$DATA_MOUNT/containerd"
EOF
# Without the data volume, Docker and containerd don't start, rather than
# start empty on the boot volume (the volume's fstab entry is nofail).
reload=no
for unit in containerd docker; do
  install -d -m 755 "/etc/systemd/system/$unit.service.d"
  if put "/etc/systemd/system/$unit.service.d/namuroh-data.conf" 644 <<EOF; then reload=yes; fi
# Written by infra/host/docker.sh: $unit's data is on the data volume.
[Unit]
RequiresMountsFor=$DATA_MOUNT/$unit
EOF
done
if [ "$reload" = yes ]; then systemctl daemon-reload; fi

echo "== Docker $DOCKER_MAJOR"
apt_get update
want=()
for p in $PACKAGES; do installed "$p" || want+=("$p"); done
# A changed DOCKER_MAJOR: the pinned major, installed now.
if installed docker-ce; then
  have=$(dpkg-query -W -f '${Version}' docker-ce | sed 's/^[0-9]*://; s/\..*//')
  if [ "$have" != "$DOCKER_MAJOR" ]; then want+=(docker-ce docker-ce-cli); fi
fi
if [ "${#want[@]}" -gt 0 ]; then
  apt_get install --no-install-recommends "${want[@]}"
else
  echo "installed already"
fi
systemctl enable --quiet containerd.service docker.service
if [ "$restart" = yes ]; then
  # Docker first, so it never runs against a containerd that's moving.
  echo "restarting containerd and Docker with the new settings"
  systemctl stop docker.socket docker.service
  systemctl restart containerd.service
fi
systemctl start docker.service

echo "== check"
root=$(docker info -f '{{.DockerRootDir}}')
backend=$(docker info -f '{{.FirewallBackend.Driver}}')
driver=$(docker info -f '{{.Driver}}')
[ "$root" = "$DATA_MOUNT/docker" ] || die "Docker's data is in $root, not $DATA_MOUNT/docker"
[ "$backend" = iptables ] || die "Docker's firewall backend is $backend, not iptables"
containerd config dump 2>/dev/null | grep -Eq "^root = [\"']$DATA_MOUNT/containerd[\"']$" ||
  die "containerd's data isn't in $DATA_MOUNT/containerd"
echo "Docker $(docker version -f '{{.Server.Version}}'), Compose $(docker compose version --short)"
echo "data: $root and $DATA_MOUNT/containerd; storage driver $driver; firewall backend $backend"
systemctl is-active --quiet namuroh-metadata-block.service ||
  die "namuroh-metadata-block.service isn't active: run metadata-block.sh"

# Data from before the move stays where it was. Nothing removes it by itself.
for old in /var/lib/docker /var/lib/containerd; do
  if [ -n "$(ls -A "$old" 2>/dev/null)" ]; then
    echo "no longer used: $old, from before Docker's data moved to $DATA_MOUNT. Remove it once nothing there is needed."
  fi
done
echo "== done"
