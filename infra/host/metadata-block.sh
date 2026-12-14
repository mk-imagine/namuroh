#!/bin/bash
# Keeps Docker's containers off the metadata endpoint (ADR 0013, #126):
# namuroh-metadata-block.service puts three rules in DOCKER-USER before
# Docker starts. The unit is the form the firewall spike tested on
# production's VM (spikes/docker-metadata, 2026-12-14): across a reboot and a
# Docker restart, no container reached the endpoint.
# Idempotent: safe to re-run. Run as root, after data-volume.sh and before
# docker.sh, so Docker's first start on a rebuilt VM is covered too:
#   ssh namuroh 'sudo bash -s' < infra/host/metadata-block.sh
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "metadata-block.sh: run as root (sudo)" >&2; exit 1; }

UNIT=namuroh-metadata-block.service
# The deployer's busybox (deploy/deployer/deployer.sh), for the check below.
BUSYBOX_IMAGE="busybox:1.37.0-musl@sha256:f6a95d611e0a8780fabdb2aec43e31275b2720dfefa3e41b16835bfc42454478"

die() { echo "metadata-block.sh: $*" >&2; exit 1; }

echo "== $UNIT"
path=/etc/systemd/system/$UNIT
cat >"$path.new" <<'EOF'
# Written by infra/host/metadata-block.sh (ADR 0013). Tested by the firewall
# spike on production's VM (spikes/docker-metadata, 2026-12-14).
#
# Docker forwards its containers' traffic through FORWARD, which jumps to
# DOCKER-USER before any of Docker's own rules. These rules keep every
# container off 169.254.0.0/16: the metadata endpoint, which hands out the
# VM's identity, and Oracle's other link-local services. DNS is the one
# exception: on Docker's default bridge, a container's resolver is
# 169.254.169.254 itself. The host's own processes, the deployer's Vault
# reader on the host's network among them, don't pass through FORWARD.
#
# Before Docker, making the chain itself, so a container Docker restarts at
# boot never runs without the rules; dockerd keeps the chain and the jump,
# and adds no duplicate. After netfilter-persistent, whose restore of
# /etc/iptables/rules.v4 replaces the whole filter table.
#
# WantedBy=, as tested: Docker starts even if this unit fails, and only the
# deployer's check, at its next deploy, would notice. RequiredBy= with
# Before= would keep Docker down instead, failing closed. Not decided yet,
# and not tested.
[Unit]
Description=Keep Docker's containers off the metadata endpoint (ADR 0013)
After=netfilter-persistent.service
Before=docker.service
PartOf=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=-/usr/sbin/iptables -N DOCKER-USER
ExecStart=/bin/sh -c 'iptables -C DOCKER-USER -d 169.254.0.0/16 -j REJECT 2>/dev/null || { iptables -I DOCKER-USER 1 -d 169.254.169.254/32 -p udp --dport 53 -j RETURN && iptables -I DOCKER-USER 2 -d 169.254.169.254/32 -p tcp --dport 53 -j RETURN && iptables -I DOCKER-USER 3 -d 169.254.0.0/16 -j REJECT; }'
ExecStart=/bin/sh -c 'iptables -C FORWARD -j DOCKER-USER 2>/dev/null || iptables -I FORWARD 1 -j DOCKER-USER'

[Install]
WantedBy=docker.service
EOF
if cmp -s "$path.new" "$path"; then
  rm -f "$path.new"
  echo "unchanged: $path"
else
  mv -f "$path.new" "$path"
  echo "wrote $path"
  systemctl daemon-reload
fi
# Enabling needs no docker.service yet: it only links the unit into
# docker.service.wants.
systemctl enable --quiet "$UNIT"
# Running its commands again adds the rules if the REJECT rule is missing,
# and nothing otherwise; the check below says whether the result is exactly
# the three rules. Restarting it leaves Docker alone: PartOf= works the
# other way.
systemctl restart "$UNIT"

echo "== check: the rules, each once, in order"
# iptables -S spells the rules out in full: -p udp becomes -p udp -m udp,
# and REJECT gains its default --reject-with.
rules=$(iptables -S DOCKER-USER | grep -- '169\.254\.' || true)
want="-A DOCKER-USER -d 169.254.169.254/32 -p udp -m udp --dport 53 -j RETURN
-A DOCKER-USER -d 169.254.169.254/32 -p tcp -m tcp --dport 53 -j RETURN
-A DOCKER-USER -d 169.254.0.0/16 -j REJECT --reject-with icmp-port-unreachable"
[ "$rules" = "$want" ] || die "DOCKER-USER's rules for 169.254.0.0/16 aren't the expected three:
$rules"
first=$(iptables -S DOCKER-USER | sed -n 2p)
[ "$first" = "$(printf '%s\n' "$want" | head -1)" ] || die "DOCKER-USER doesn't start with the rules: $first"
[ "$(iptables -S FORWARD | grep -cx -- '-A FORWARD -j DOCKER-USER')" -eq 1 ] ||
  die "FORWARD doesn't jump to DOCKER-USER exactly once"
[ "$(iptables -S FORWARD | sed -n 2p)" = "-A FORWARD -j DOCKER-USER" ] ||
  die "FORWARD's first rule isn't the jump to DOCKER-USER"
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
else
  echo "== Docker isn't running yet: docker.sh starts it with the rules in place"
fi
echo "== done"
