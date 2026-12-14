#!/bin/sh
# Creates a WireGuard peer for an admin's device and registers it on
# production's VM (ADR 0017).
#
#   NAMUROH_ENDPOINT=<public_ip>:51820 infra/client/wg-new-peer.sh PEER_NAME TUNNEL_IP [TUNNEL_NAME]
#   e.g. infra/client/wg-new-peer.sh mac 10.89.0.2
#
# It reaches the VM as `ssh namuroh` (infra/README.md, "Admin access"). Before
# the tunnel is up, or for break-glass access, set NAMUROH_SSH_HOSTNAME to the
# VM's public IP; HostKeyAlias keeps the host key check working.
#
# Keys are made on this Mac in a throwaway container: the device's private key
# never leaves this Mac and nothing secret is printed. The script writes
# TUNNEL_NAME.conf (default namuroh.conf) into a new private folder; import it
# into the WireGuard app, then delete the folder.
set -eu

name=${1:?usage: wg-new-peer.sh PEER_NAME TUNNEL_IP [TUNNEL_NAME]}
ip=${2:?usage: wg-new-peer.sh PEER_NAME TUNNEL_IP [TUNNEL_NAME]}
tunnel=${3:-namuroh}
endpoint=${NAMUROH_ENDPOINT:?set NAMUROH_ENDPOINT=<public ip>:51820}
host=${NAMUROH_SSH:-namuroh}
here=$(cd "$(dirname "$0")" && pwd -P)

# shellcheck disable=SC2029 # callers build their commands on this Mac on purpose
vm() {
  if [ -n "${NAMUROH_SSH_HOSTNAME:-}" ]; then
    ssh -o "HostName=$NAMUROH_SSH_HOSTNAME" "$host" "$@"
  else
    ssh "$host" "$@"
  fi
}

keys=$(docker run --rm alpine:3 sh -c \
  'apk add -q wireguard-tools >/dev/null 2>&1 && k=$(wg genkey) && echo "$k" && echo "$k" | wg pubkey && wg genpsk')
priv=$(printf '%s\n' "$keys" | sed -n 1p)
pub=$(printf '%s\n' "$keys" | sed -n 2p)
psk=$(printf '%s\n' "$keys" | sed -n 3p)
unset keys
for k in "$priv" "$pub" "$psk"; do
  printf '%s' "$k" | grep -Eq '^[A-Za-z0-9+/]{43}=$' || { echo "key generation failed" >&2; exit 1; }
done

# Install or refresh the peer helper on the VM, then register this peer.
vm 'sudo tee /usr/local/sbin/namuroh-wg-add-peer >/dev/null && sudo chmod 755 /usr/local/sbin/namuroh-wg-add-peer' \
  <"$here/../host/wg-add-peer.sh"
printf '%s\n' "$psk" | vm "sudo /usr/local/sbin/namuroh-wg-add-peer $name $ip $pub"
server_pub=$(vm 'sudo wg show wg0 public-key')

umask 077
out=$(mktemp -d -t namuroh-wg)
cat >"$out/$tunnel.conf" <<EOF
[Interface]
PrivateKey = $priv
Address = $ip/32

[Peer]
PublicKey = $server_pub
PresharedKey = $psk
Endpoint = $endpoint
AllowedIPs = 10.89.0.1/32
PersistentKeepalive = 25
EOF
unset priv psk
echo "wrote $out/$tunnel.conf: import it into WireGuard, then: rm -r '$out'"
