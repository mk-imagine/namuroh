#!/bin/sh
# shellcheck disable=SC2329 # the helpers run through check
# metadata-block.sh's test, in containers alone: the host's own firewall and
# networks aren't touched, and nothing outside is asked for anything.
#   The script, run as the runbook runs it, over stdin, in a container that
#   stands in for the VM: its iptables is real, in a network namespace of its
#   own; systemd and Docker are stand-ins. What it refuses, what it writes,
#   what its own checks catch, and the way back.
#   Its rules, with that container forwarding between four networks: an
#   ordinary one, the ways out's, Docker's default bridge, and the outside.
#   What each reaches with the egress rules, without them, and with each
#   rule left out in turn, which must show: a rule no check would miss fails.
# Its containers may change their own network (NET_ADMIN), no more. Removes
# all it made. Needs only Docker, which builds its image once from Alpine's
# packages.
set -eu
cd "$(dirname "$0")"
RUN_ID="metadata-block-test-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
WORK="$(mktemp -d)"
NETS="app out dock wan"
cleanup() {
  for c in vm $NETS; do docker rm -f "$RUN_ID-$c" >/dev/null 2>&1 || true; done
  for n in $NETS; do docker network rm "$RUN_ID-$n" >/dev/null 2>&1 || true; done
  docker rmi -f "$RUN_ID" >/dev/null 2>&1 || true
  rm -rf "${WORK:?}"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

failures=0
check() { # LABEL COMMAND...
  label="$1"; shift
  if "$@"; then echo "PASS: $label"
  else echo "FAIL: $label"; tail -6 "$WORK/out" 2>/dev/null | sed 's/^/    /'; failures=$((failures + 1)); fi
}
fails() { ! "$@"; }
is() { [ "$1" = "$2" ] || { printf '    got:\n%s\n    wanted:\n%s\n' "$1" "$2"; return 1; }; }

# --- The VM's stand-in, and what's around it ----------------------------------
# The deployer's own Alpine image, pinned there, with what the script needs.
BASE="$(sed -n 's/^DOCKER_CLI_IMAGE="\(.*\)"$/\1/p' ../../deploy/deployer/deployer.sh)"
docker build -q -t "$RUN_ID" --build-arg "BASE=$BASE" - >/dev/null <<'IMAGE'
ARG BASE
FROM $BASE
RUN apk add --no-cache bash iptables iproute2 busybox-extras && mkdir -p /state /etc/systemd/system && \
  { [ -e /usr/sbin/iptables-restore ] || ln -s "$(command -v iptables-restore)" /usr/sbin/iptables-restore; }
ENTRYPOINT []
IMAGE
mkdir "$WORK/bin"
# systemd, as far as the script uses it: the unit's own commands, run from
# the file the script wrote; what's active is a file in /state.
cat > "$WORK/bin/systemctl" <<'STANDIN'
#!/bin/sh
unit=namuroh-metadata-block.service file=/etc/systemd/system/namuroh-metadata-block.service
run() { sed -n "s/^$1=//p" "$file" > /state/commands; while read -r line; do sh -c "$line" </dev/null || exit 1; done < /state/commands; }
echo "$*" >> /state/systemctl
case "$*" in
  daemon-reload|"reset-failed $unit") ;;
  "reenable --quiet $unit")
    mkdir -p /etc/systemd/system/docker.service.requires
    ln -sfn "$file" "/etc/systemd/system/docker.service.requires/$unit" ;;
  "is-active --quiet docker.service") [ -e /state/docker ] ;;
  "is-active --quiet $unit") [ -e /state/active ] ;;
  "start $unit") run ExecStart; touch /state/active ;;
  "reload $unit") run ExecReload ;;
  "cat docker.service") exit 1 ;;
  *) echo "the systemctl stand-in: $*?" >&2; exit 64 ;;
esac
STANDIN
# Docker, the same: the front door's containers, the site's networks, and
# what a container on a network reaches ("NETWORK HOST PORT" lines).
cat > "$WORK/bin/docker" <<'STANDIN'
#!/bin/sh
case "$*" in
  "pull -q "*) ;;
  "ps -aq "*network=namuroh_front) cat /state/on-front ;;
  "ps -aq "*) cat /state/front-door ;;
  "network ls "*) cat /state/networks ;;
  "run --rm --network bridge "*" nslookup ghcr.io") ;;
  "run --rm --network "*" nc -z -w 3 "*) [ ! -e /state/no-probe ] || exit 125; grep -qxF "$4 ${10} ${11}" /state/reach ;;
  *) echo "the docker stand-in: $*?" >&2; exit 64 ;;
esac
STANDIN
chmod 755 "$WORK" "$WORK/bin" "$WORK/bin/"*

for n in $NETS; do docker network create "$RUN_ID-$n" >/dev/null; done
start() { # NAME NETWORK [OPTION...]
  name="$1" net="$2"; shift 2
  docker run -d --init --name "$RUN_ID-$name" --network "$RUN_ID-$net" --cap-add NET_ADMIN "$@" "$RUN_ID" sleep 86400 >/dev/null
}
in_() { c="$1"; shift; docker exec -i "$RUN_ID-$c" "$@"; }
start vm app --sysctl net.ipv4.ip_forward=1 -v "$WORK/bin:/standins:ro"
for n in out dock wan; do docker network connect "$RUN_ID-$n" "$RUN_ID-vm"; done
# Each network's interface on the VM, by the names Docker gives its bridges,
# with addresses of the test's own in place of Docker's. Nothing has a route
# to anywhere else.
in_ vm sh -eu <<'SETUP'
i=0
for pair in br-app=172.30.1.1/24 br-out=10.90.0.1/28 docker0=172.30.9.1/24 wan0=198.51.100.1/24; do
  ip link set "eth$i" down; ip addr flush dev "eth$i"; ip link set "eth$i" name "${pair%%=*}"
  ip link set "${pair%%=*}" up; ip addr add "${pair#*=}" dev "${pair%%=*}"
  i=$((i + 1))
done
ip route add 169.254.0.0/16 dev wan0
SETUP
join() { # NETWORK ADDRESS/BITS ROUTER
  start "$1" "$1"
  # shellcheck disable=SC2016 # expanded by the container's shell
  in_ "$1" sh -euc 'ip addr flush dev eth0; ip addr add "$1" dev eth0; ip route add default via "$2"' sh "$2" "$3" </dev/null
}
join app 172.30.1.2/24 172.30.1.1
join out 10.90.0.2/28 10.90.0.1
join dock 172.30.9.2/24 172.30.9.1
join wan 198.51.100.2/24 198.51.100.1
for c in app dock; do docker exec -d "$RUN_ID-$c" nc -lk -p 8080 -e true; done
# Outside: an ordinary host, and the metadata endpoint with a neighbor of its.
in_ wan sh -euc 'ip addr add 169.254.169.254/32 dev eth0; ip addr add 169.254.0.2/32 dev eth0
  echo "name.test 198.51.100.9" > /etc/dnsd.conf' </dev/null
for p in 53 80 443 1521 8443; do docker exec -d "$RUN_ID-wan" nc -lk -p "$p" -e true; done
docker exec -d "$RUN_ID-wan" dnsd -i 169.254.169.254

# What each container reaches, a line each.
probe() { # CONTAINER NAME=HOST:PORT...
  c="$1"; shift
  # shellcheck disable=SC2016 # expanded by the container's shell
  in_ "$c" sh -c 'c="$1"; shift
    for p in "$@"; do
      at="${p#*=}" r=no
      if [ "$at" = dns ]; then
        if nslookup -type=a name.test 169.254.169.254 2>/dev/null | grep -q 198.51.100.9; then r=yes; fi
      elif nc -z -w 2 "${at%:*}" "${at#*:}" 2>/dev/null; then r=yes; fi
      echo "$c: ${p%%=*} $r"
    done' sh "$c" "$@" </dev/null
}
matrix() {
  for c in app out; do
    probe "$c" https=198.51.100.2:443 http=198.51.100.2:80 another-port=198.51.100.2:8443 database=198.51.100.2:1521 \
      names=dns names-over-tcp=169.254.169.254:53 metadata=169.254.169.254:80 metadata-443=169.254.169.254:443 \
      link-local-1521=169.254.0.2:1521
  done
  probe dock https=198.51.100.2:443 http=198.51.100.2:80 metadata-443=169.254.169.254:443
  probe wan front-door=172.30.1.2:8080 default-bridge=172.30.9.2:8080
}
WITH_EGRESS="app: https no
app: http no
app: another-port no
app: database yes
app: names yes
app: names-over-tcp yes
app: metadata no
app: metadata-443 no
app: link-local-1521 no
out: https yes
out: http no
out: another-port no
out: database yes
out: names yes
out: names-over-tcp yes
out: metadata no
out: metadata-443 no
out: link-local-1521 no
dock: https yes
dock: http no
dock: metadata-443 no
wan: front-door yes
wan: default-bridge yes"
METADATA_ONLY="$(printf '%s\n' "$WITH_EGRESS" | sed -E 's/: (https|http|another-port) no$/: \1 yes/')"
OPEN="$(printf '%s\n' "$WITH_EGRESS" | sed 's/ no$/ yes/')"

sleep 1
check "with no rules, all of it is in reach, or the checks below prove nothing" is "$(matrix)" "$OPEN"

# --- The script ---------------------------------------------------------------
# As the runbook runs it: read from stdin, by root.
script() { in_ vm env PATH="/standins:/usr/sbin:/usr/bin:/sbin:/bin" bash -s -- "$@" < metadata-block.sh > "$WORK/out" 2>&1; }
refused() { ! script "$@"; }
said() { grep -qF -- "$1" "$WORK/out"; }
# shellcheck disable=SC2016 # expanded by the container's shell
state() { in_ vm sh -c 'cat > "/state/$1"' sh "$1"; }
chain() { in_ vm iptables -S DOCKER-USER </dev/null | grep '^-A' || true; }
file() { in_ vm cat /etc/namuroh/docker-user.rules </dev/null; }
rules_of() { bash metadata-block.sh --print "$@" | grep '^-A'; }
starts() { in_ vm grep -c '^start ' /state/systemctl </dev/null; }
settings() { # PORT
  in_ vm sh -c 'cat > /etc/namuroh/settings.env' <<SETTINGS
SITE_HOST=site.test
DB_DSN=(description= (retry_count=20)(address=(protocol=tcps)(port=$1)(host=db.test))(connect_data=(service_name=x_tp.test))(security=(ssl_server_dn_match=yes)))
SETTINGS
}

check "--print: prints the rules, as any user" test "$(rules_of | wc -l)" -eq 10
check "--print --metadata-only: the first three" is "$(rules_of --metadata-only)" "$(rules_of | head -3)"
check "an unknown option: refused" refused --no-such-option
check "  ... saying how" said "usage: metadata-block.sh [--metadata-only] [--print]"
check "  ... nothing written" fails in_ vm test -e /etc/namuroh </dev/null

check "a new VM, before Docker: runs" script
check "  ... the chain is the rules printed" is "$(chain)" "$(rules_of)"
check "  ... Docker requires the unit" in_ vm test -L /etc/systemd/system/docker.service.requires/namuroh-metadata-block.service </dev/null
check "  ... started" is "$(starts)" 1
check "a second run: runs" script
check "  ... nothing to write" said "unchanged: /etc/namuroh/docker-user.rules"
in_ vm iptables -F DOCKER-USER </dev/null
check "a chain emptied by hand: a run repairs it" script
check "  ... whole" is "$(chain)" "$(rules_of)"

# With Docker up, and a release that has its ways out.
: | state docker
echo 0123456789ab | state front-door
echo 0123456789ab | state on-front
printf 'namuroh_%s\n' render front default exit | state networks
REACH="bridge ghcr.io 443
namuroh_front ghcr.io 443
namuroh_exit ghcr.io 443
namuroh_default db.test 1521"
printf '%s\n' "$REACH" | state reach
settings 1521
check "--metadata-only, the way back: runs" script --metadata-only
check "  ... the first three rules alone" is "$(chain)" "$(rules_of --metadata-only)"
check "  ... reloaded, never restarted, which would restart Docker" is "$(starts)" 1
before="$(chain)" file_before="$(file)"
settings 1522
check "the database on another port: refused" refused
check "  ... saying so" said "the database's port in /etc/namuroh/settings.env is '1522', and the rules leave open 1521 alone: nothing changed"
check "  ... printing nothing else of its address" fails said db.test
check "  ... nothing changed" is "$(chain)$(file)" "$before$file_before"
settings 1521
: | state on-front
check "a release from before the egress proxies: refused" refused
check "  ... saying so" said "the site runs a release from before the egress proxies"
check "  ... nothing changed" is "$(chain)$(file)" "$before$file_before"
check "  ... and --metadata-only still runs" script --metadata-only
: | state front-door
check "nothing deployed yet: runs" script
echo 0123456789ab | state front-door
echo 0123456789ab | state on-front
check "a release with them: runs" script
check "  ... the chain is the rules printed" is "$(chain)" "$(rules_of)"
check "  ... each network checked" is "$(grep '^namuroh_' "$WORK/out")" "namuroh_default: no way out
namuroh_default: reaches the database
namuroh_exit: a way out
namuroh_front: a way out
namuroh_render: no way out"
without() { printf '%s\n' "$REACH" | grep -vxF "$1" | state reach; }
with() { printf '%s\n' "$REACH" "$1" | state reach; }
while IFS='|' read -r how line why; do
  "$how" "$line"
  check "its own check, $how $line: fails" refused
  check "  ... saying why" said "$why"
done <<'CASES'
with|bridge 169.254.169.254 80|a container reaches 169.254.169.254:80
with|bridge ghcr.io 80|a container reaches ghcr.io:80, so the egress rules don't hold
with|namuroh_default ghcr.io 443|a container on namuroh_default reaches ghcr.io:443, so the egress rules don't hold
with|namuroh_render ghcr.io 443|a container on namuroh_render reaches ghcr.io:443, so the egress rules don't hold
without|bridge ghcr.io 443|the deployer's tools can't reach ghcr.io:443
without|namuroh_front ghcr.io 443|namuroh_front is a way out, and can't reach ghcr.io:443
without|namuroh_exit ghcr.io 443|namuroh_exit is a way out, and can't reach ghcr.io:443
without|namuroh_default db.test 1521|a container on namuroh_default can't reach the database
CASES
check "  ... and naming the way back" said "metadata-block.sh --metadata-only"
printf '%s\n' "$REACH" | state reach
: | state no-probe
check "a probe that can't run: fails, not taken for out of reach" refused
check "  ... saying so" said "didn't run (exit 125)"
in_ vm rm /state/no-probe </dev/null

# --- The rules ----------------------------------------------------------------
apply() { in_ vm iptables-restore --wait --noflush; }
bash metadata-block.sh --print --metadata-only | apply
check "the metadata endpoint's rules alone: only it is out of reach" is "$(matrix)" "$METADATA_ONLY"
bash metadata-block.sh --print | apply
check "with the egress rules: each network reaches what it should, and no more" is "$(matrix)" "$WITH_EGRESS"
rules_of > "$WORK/rules"
while read -r rule; do
  bash metadata-block.sh --print | grep -vxF -- "$rule" | apply
  matrix > "$WORK/got"
  check "without '${rule#-A DOCKER-USER }', something changes" fails test "$(cat "$WORK/got")" = "$WITH_EGRESS"
  printf '%s\n' "$WITH_EGRESS" | grep -vxF -f "$WORK/got" | sed 's/^/    no longer: /' || true
done < "$WORK/rules"

[ "$failures" -eq 0 ] && echo "ALL PASS" || echo "$failures FAILED"
exit "$failures"
