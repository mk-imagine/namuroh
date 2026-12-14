#!/bin/bash
# Keeps Docker's containers off the metadata endpoint (ADR 0013, #126):
# namuroh-metadata-block.service writes DOCKER-USER whole before Docker
# starts, and Docker requires it, so Docker doesn't start without it.
# It builds on the form the firewall spike tested on production's VM
# (spikes/docker-metadata, 2026-12-14), with the changes the unit's comment
# names. This script's own check confirms them.
# Idempotent: safe to re-run, and a re-run repairs a broken chain without
# restarting Docker. Run as root, after data-volume.sh and before docker.sh,
# so Docker's first start on a rebuilt VM is covered too:
#   ssh namuroh 'sudo bash -s' < infra/host/metadata-block.sh
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "metadata-block.sh: run as root (sudo)" >&2; exit 1; }

UNIT=namuroh-metadata-block.service
RULES=/etc/namuroh/docker-user.rules
# The deployer's busybox (deploy/deployer/deployer.sh), for the check below.
BUSYBOX_IMAGE="busybox:1.37.0-musl@sha256:f6a95d611e0a8780fabdb2aec43e31275b2720dfefa3e41b16835bfc42454478"

die() { echo "metadata-block.sh: $*" >&2; exit 1; }

# put PATH: writes stdin to PATH if it differs; fails if it doesn't.
put() {
  local tmp
  tmp=$(mktemp "$1.XXXXXX")
  cat >"$tmp"
  chmod 644 "$tmp"
  if cmp -s "$tmp" "$1"; then rm -f "$tmp"; echo "unchanged: $1"; return 1; fi
  mv -f "$tmp" "$1"
  echo "wrote $1"
}

echo "== $UNIT"
install -d -m 755 /etc/namuroh
changed=no
# The whole chain, in iptables-restore's format. With --noflush, the
# chain's line makes DOCKER-USER if it's missing and empties it if not;
# every other chain is left alone. All in one step, or nothing on an error:
# never a moment with the chain empty, even when applied while Docker runs.
if put "$RULES" <<'EOF'; then changed=yes; fi
# Written by infra/host/metadata-block.sh (ADR 0013): DOCKER-USER, whole.
# Read by namuroh-metadata-block.service with iptables-restore --noflush.
*filter
:DOCKER-USER - [0:0]
-A DOCKER-USER -d 169.254.169.254/32 -p udp -m udp --dport 53 -j RETURN
-A DOCKER-USER -d 169.254.169.254/32 -p tcp -m tcp --dport 53 -j RETURN
-A DOCKER-USER -d 169.254.0.0/16 -j REJECT --reject-with icmp-port-unreachable
COMMIT
EOF
if put "/etc/systemd/system/$UNIT" <<'EOF'; then changed=yes; fi
# Written by infra/host/metadata-block.sh (ADR 0013).
#
# Docker forwards its containers' traffic through FORWARD, which jumps to
# DOCKER-USER before any of Docker's own rules. The rules in
# /etc/namuroh/docker-user.rules keep every container off 169.254.0.0/16:
# the metadata endpoint, which hands out the VM's identity, and Oracle's
# other link-local services. DNS is the one exception: on Docker's default
# bridge, a container's resolver is 169.254.169.254 itself. The host's own
# processes, the deployer's Vault reader on the host's network among them,
# don't pass through FORWARD.
#
# Each run writes DOCKER-USER whole, in one step: made if missing, emptied,
# then the three rules, so a broken chain comes back exactly right. Docker
# leaves the chain to administrators, so nothing else belongs in it. The
# jump from FORWARD is added only if it's missing.
#
# Before Docker, so a container Docker restarts at boot never runs without
# the rules; dockerd keeps the chain and the jump, and adds no duplicate.
# After netfilter-persistent, whose restore of /etc/iptables/rules.v4
# replaces the whole filter table.
#
# Fails closed: docker.service requires this unit, so if it fails, Docker
# doesn't start, and the site stays down until the rule is fixed. A restart
# of Docker runs it again first (PartOf=). Restarting or stopping this unit
# restarts or stops Docker too; reload it to apply the rules again while
# Docker runs.
#
# Changed from the form the firewall spike tested (spikes/docker-metadata,
# 2026-12-14): RequiredBy= in place of WantedBy=; the chain written whole
# by iptables-restore, in place of a check on the REJECT rule alone; and
# ExecReload=. metadata-block.sh's own check, and a first run on the VM,
# confirm them.
[Unit]
Description=Keep Docker's containers off the metadata endpoint (ADR 0013)
After=netfilter-persistent.service
Before=docker.service
PartOf=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/iptables-restore --wait --noflush /etc/namuroh/docker-user.rules
ExecStart=/bin/sh -c 'iptables -C FORWARD -j DOCKER-USER 2>/dev/null || iptables -I FORWARD 1 -j DOCKER-USER'
ExecReload=/usr/sbin/iptables-restore --wait --noflush /etc/namuroh/docker-user.rules
ExecReload=/bin/sh -c 'iptables -C FORWARD -j DOCKER-USER 2>/dev/null || iptables -I FORWARD 1 -j DOCKER-USER'

[Install]
RequiredBy=docker.service
EOF
if [ "$changed" = yes ]; then systemctl daemon-reload; fi
# reenable: links the unit into docker.service.requires, and drops a link
# from an earlier [Install], such as the spike's docker.service.wants.
# Needs no docker.service yet.
systemctl reenable --quiet "$UNIT"
# Applies the rules again, which repairs a broken chain. While the unit is
# active, by reload, never restart: Docker requires the unit, so restarting
# it would restart Docker and every container.
if systemctl is-active --quiet "$UNIT"; then
  systemctl reload "$UNIT"
else
  # After failures, systemd's start limit may refuse it for a while; this
  # run is the deliberate retry.
  systemctl reset-failed "$UNIT" 2>/dev/null || true
  systemctl start "$UNIT"
fi

echo "== check: the chain, exactly"
chain=$(iptables -S DOCKER-USER)
want="-N DOCKER-USER
-A DOCKER-USER -d 169.254.169.254/32 -p udp -m udp --dport 53 -j RETURN
-A DOCKER-USER -d 169.254.169.254/32 -p tcp -m tcp --dport 53 -j RETURN
-A DOCKER-USER -d 169.254.0.0/16 -j REJECT --reject-with icmp-port-unreachable"
[ "$chain" = "$want" ] || die "DOCKER-USER isn't exactly the three rules:
$chain"
[ "$(iptables -S FORWARD | grep -cx -- '-A FORWARD -j DOCKER-USER')" -eq 1 ] ||
  die "FORWARD doesn't jump to DOCKER-USER exactly once"
[ "$(iptables -S FORWARD | sed -n 2p)" = "-A FORWARD -j DOCKER-USER" ] ||
  die "FORWARD's first rule isn't the jump to DOCKER-USER"
[ -L "/etc/systemd/system/docker.service.requires/$UNIT" ] || die "docker.service doesn't require $UNIT"
[ ! -e "/etc/systemd/system/docker.service.wants/$UNIT" ] || die "$UNIT is still in docker.service.wants"
echo "ok"

if systemctl is-active --quiet docker.service; then
  echo "== check: from a container on Docker's default bridge"
  # A bare TCP connect, as the deployer's check: the endpoint answers a
  # request without Oracle's header with 401, which looks like a success.
  # Only nc's own failure (1) counts as out of reach; Docker's own errors
  # (125 and up) mean nothing was checked.
  docker pull -q "$BUSYBOX_IMAGE" >/dev/null </dev/null
  rc=0
  docker run --rm --network bridge "$BUSYBOX_IMAGE" nc -z -w 3 169.254.169.254 80 </dev/null || rc=$?
  [ "$rc" -ne 0 ] || die "a container reaches 169.254.169.254:80"
  [ "$rc" -eq 1 ] || die "the check from a container didn't run (exit $rc)"
  echo "the metadata endpoint: out of reach"
  docker run --rm --network bridge "$BUSYBOX_IMAGE" nslookup ghcr.io </dev/null >/dev/null ||
    die "a container can't resolve names: the rules for port 53"
  echo "DNS: works"
elif systemctl cat docker.service >/dev/null 2>&1; then
  # Installed but down: after a failure of this unit, Docker waits for a
  # start by hand, or for the next connection to its socket. Failed starts
  # count against Docker's own start limit (3 a minute), hence reset-failed.
  echo "== Docker is installed but not running. With the rule right, start it:"
  echo "   sudo systemctl reset-failed docker.service && sudo systemctl start docker.service"
else
  echo "== Docker isn't installed yet: docker.sh starts it with the rules in place"
fi
echo "== done"
