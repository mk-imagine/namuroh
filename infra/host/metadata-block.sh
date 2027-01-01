#!/bin/bash
# Keeps Docker's containers off the metadata endpoint (ADR 0013, #126), and
# says what they may reach outside the VM (ADR 0021, "Egress"):
# namuroh-metadata-block.service writes DOCKER-USER whole before Docker
# starts, and Docker requires it, so Docker doesn't start without it.
# It builds on the form the firewall spike tested on production's VM
# (spikes/docker-metadata, 2026-12-14), with the changes the unit's comment
# names. This script's own check confirms them.
# Idempotent: safe to re-run, and a re-run repairs a broken chain without
# restarting Docker. Run as root, after data-volume.sh and before docker.sh,
# so Docker's first start on a rebuilt VM is covered too:
#   ssh namuroh 'sudo bash -s' < infra/host/metadata-block.sh
# Two options, after `bash -s --`:
#   --metadata-only  the metadata endpoint's rules alone, as before the
#                    egress rules: the way back from them, and what a release
#                    from before the egress proxies needs (deploy/README.md)
#   --print          prints the rules, and changes nothing. Needs no root
# While Docker runs, it first makes sure that the egress rules would cut off
# nothing the site needs, and changes nothing if they would.
# Its test: metadata-block-test.sh.
set -euo pipefail

UNIT=namuroh-metadata-block.service
RULES=/etc/namuroh/docker-user.rules
PROJECT=namuroh
# The site's two ways out, by their networks' names in production's compose
# file, which puts both in 10.90.0.0/24.
WAYS_OUT="${PROJECT}_front ${PROJECT}_exit"
# The site's settings, for the database's address, and the one port the
# egress rules leave it.
SETTINGS=/etc/namuroh/settings.env
DB_PORT=1521
# The registry, which the deployer's tools need from Docker's default bridge.
WEB_HOST=ghcr.io
# The deployer's busybox (deploy/deployer/deployer.sh), for the check below.
BUSYBOX_IMAGE="busybox:1.37.0-musl@sha256:f6a95d611e0a8780fabdb2aec43e31275b2720dfefa3e41b16835bfc42454478"

die() { echo "metadata-block.sh: $*" >&2; exit 1; }

egress=yes print=no
for arg in "$@"; do
  case "$arg" in
    --metadata-only) egress=no ;;
    --print) print=yes ;;
    *) echo "usage: metadata-block.sh [--metadata-only] [--print]" >&2; exit 2 ;;
  esac
done

# The whole chain, in iptables-restore's format, each rule written as
# `iptables -S` prints it, for the check below. The last one tells the
# deployer that the egress rules are in (deploy/deployer/deployer.sh).
rules() {
  cat <<'EOF'
# Written by infra/host/metadata-block.sh: DOCKER-USER, whole. Read by
# namuroh-metadata-block.service with iptables-restore --noflush.
*filter
:DOCKER-USER - [0:0]
# The metadata endpoint and Oracle's other link-local services: out of reach,
# DNS aside (ADR 0013).
-A DOCKER-USER -d 169.254.169.254/32 -p udp -m udp --dport 53 -j RETURN
-A DOCKER-USER -d 169.254.169.254/32 -p tcp -m tcp --dport 53 -j RETURN
-A DOCKER-USER -d 169.254.0.0/16 -j REJECT --reject-with icmp-port-unreachable
EOF
  if [ "$egress" = yes ]; then
    cat <<'EOF'
# What a container may reach outside the VM (ADR 0021, "Egress"). First, what
# doesn't leave it: traffic to a container, a visitor's among it; and every
# answer.
-A DOCKER-USER -o br-+ -j RETURN
-A DOCKER-USER -o docker0 -j RETURN
-A DOCKER-USER -m conntrack --ctstate RELATED,ESTABLISHED -j RETURN
# The database's port, from any network.
-A DOCKER-USER -p tcp -m tcp --dport 1521 -j RETURN
# HTTPS: from the site's two ways out (deploy/release/compose.yaml, `front`
# and `exit`), and from the deployer's tools, on Docker's default bridge.
-A DOCKER-USER -s 10.90.0.0/24 -p tcp -m tcp --dport 443 -j RETURN
-A DOCKER-USER -i docker0 -p tcp -m tcp --dport 443 -j RETURN
# Nothing else.
-A DOCKER-USER -j REJECT --reject-with icmp-port-unreachable
EOF
  fi
  echo COMMIT
}
if [ "$print" = yes ]; then rules; exit 0; fi
[ "$(id -u)" -eq 0 ] || { echo "metadata-block.sh: run as root (sudo)" >&2; exit 1; }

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

docker_runs() { systemctl is-active --quiet docker.service; }

# db port|host: the database's, from the site's settings, each once, a line
# each. Nothing else of the descriptor is printed.
db() {
  { sed -n 's/^DB_DSN=//p' "$SETTINGS" | tail -1 | grep -oiE "\( *$1 *= *[^() ]+ *\)" || true; } |
    sed -E 's/^[^=]*= *//; s/ *\)$//' | sort -u
}

# The front door's containers, running or not, with FILTER... as well.
front_door() {
  docker ps -aq --filter "label=com.docker.compose.project=$PROJECT" --filter label=com.docker.compose.service=proxy "$@"
}

if [ "$egress" = yes ] && docker_runs; then
  echo "== check: what the egress rules would cut off"
  if [ -f "$SETTINGS" ]; then
    port=$(db port | tr '\n' ' ')
    [ "${port% }" = "$DB_PORT" ] ||
      die "the database's port in $SETTINGS is '${port% }', and the rules leave open $DB_PORT alone: nothing changed"
    echo "the database's port: $DB_PORT, as the rules have it"
  fi
  [ -z "$(front_door)" ] || [ -n "$(front_door --filter "network=${PROJECT}_front")" ] ||
    die "the site runs a release from before the egress proxies, which the rules would leave with no way out: deploy one that has them first. Nothing changed"
  echo "the site's ways out: there, or nothing is deployed yet"
fi

echo "== $UNIT"
install -d -m 755 /etc/namuroh
changed=no
# With --noflush, the chain's line makes DOCKER-USER if it's missing and
# empties it if not; every other chain is left alone. All in one step, or
# nothing on an error: never a moment with the chain empty, even when applied
# while Docker runs.
if rules | put "$RULES"; then changed=yes; fi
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
# don't pass through FORWARD. After them come the egress rules (ADR 0021),
# what a container may reach outside the VM: the file says what each is for.
#
# Each run writes DOCKER-USER whole, in one step: made if missing, emptied,
# then the file's rules, so a broken chain comes back exactly right. Docker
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
$(rules | grep '^-A ')"
[ "$chain" = "$want" ] || die "DOCKER-USER isn't exactly the rules in $RULES:
$chain"
[ "$(iptables -S FORWARD | grep -cx -- '-A FORWARD -j DOCKER-USER')" -eq 1 ] ||
  die "FORWARD doesn't jump to DOCKER-USER exactly once"
[ "$(iptables -S FORWARD | sed -n 2p)" = "-A FORWARD -j DOCKER-USER" ] ||
  die "FORWARD's first rule isn't the jump to DOCKER-USER"
[ -L "/etc/systemd/system/docker.service.requires/$UNIT" ] || die "docker.service doesn't require $UNIT"
[ ! -e "/etc/systemd/system/docker.service.wants/$UNIT" ] || die "$UNIT is still in docker.service.wants"
echo "ok"

# connects NETWORK HOST PORT: a bare TCP connect from a container there, as
# the deployer's check: the metadata endpoint answers a request without
# Oracle's header with 401, which looks like a success. Only nc's own failure
# (1) counts as out of reach; Docker's own errors (125 and up) mean nothing
# was checked.
connects() {
  local rc=0
  docker run --rm --network "$1" "$BUSYBOX_IMAGE" nc -z -w 3 "$2" "$3" </dev/null || rc=$?
  [ "$rc" -le 1 ] || die "the check from a container on $1 didn't run (exit $rc)"
  return "$rc"
}

if docker_runs; then
  echo "== check: from a container on Docker's default bridge"
  docker pull -q "$BUSYBOX_IMAGE" >/dev/null </dev/null
  if connects bridge 169.254.169.254 80; then die "a container reaches 169.254.169.254:80"; fi
  echo "the metadata endpoint: out of reach"
  docker run --rm --network bridge "$BUSYBOX_IMAGE" nslookup "$WEB_HOST" </dev/null >/dev/null ||
    die "a container can't resolve names: the rules for port 53"
  echo "DNS: works"
  if [ "$egress" = yes ]; then
    undo="To take the egress rules out again: metadata-block.sh --metadata-only (deploy/README.md)"
    connects bridge "$WEB_HOST" 443 || die "the deployer's tools can't reach $WEB_HOST:443. $undo"
    if connects bridge "$WEB_HOST" 80; then die "a container reaches $WEB_HOST:80, so the egress rules don't hold. $undo"; fi
    echo "$WEB_HOST: in reach, on port 443 alone"
    echo "== check: from a container on each of the site's networks"
    for net in $(docker network ls --filter "label=com.docker.compose.project=$PROJECT" --format '{{.Name}}' | sort); do
      case " $WAYS_OUT " in
        *" $net "*)
          connects "$net" "$WEB_HOST" 443 || die "$net is a way out, and can't reach $WEB_HOST:443. $undo"
          echo "$net: a way out" ;;
        *)
          if connects "$net" "$WEB_HOST" 443; then die "a container on $net reaches $WEB_HOST:443, so the egress rules don't hold. $undo"; fi
          echo "$net: no way out" ;;
      esac
      if [ "$net" = "${PROJECT}_default" ] && [ -f "$SETTINGS" ]; then
        for host in $(db host); do
          connects "$net" "$host" "$DB_PORT" || die "a container on $net can't reach the database. $undo"
          echo "$net: reaches the database"
        done
      fi
    done
  fi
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
