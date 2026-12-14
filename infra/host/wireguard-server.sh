#!/bin/bash
# WireGuard on production's VM (wg0, 10.89.0.1/24): admins' way in (ADR 0017).
# Idempotent. Run as root, after base.sh:
#   ssh namuroh 'sudo bash -s' < infra/host/wireguard-server.sh
# Prints only the server's public key. Add devices with infra/client/wg-new-peer.sh.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "wireguard-server.sh: run as root (sudo)" >&2; exit 1; }

# The stack's wireguard_port.
WG_PORT=${WG_PORT:-51820}
WG_ADDR=10.89.0.1/24
conf=/etc/wireguard/wg0.conf

umask 077
install -d -m 700 /etc/wireguard
if [ ! -s "$conf" ]; then
  key=$(wg genkey)
  printf '[Interface]\nAddress = %s\nListenPort = %s\nPrivateKey = %s\n' \
    "$WG_ADDR" "$WG_PORT" "$key" >"$conf"
  unset key
fi
chmod 600 "$conf"

systemctl enable --now wg-quick@wg0 >/dev/null 2>&1
systemctl is-active --quiet wg-quick@wg0
wg show wg0 public-key
