#!/bin/bash
# Adds (or updates) one WireGuard peer on the VM's wg0 without dropping the
# others. Installed on the VM as /usr/local/sbin/namuroh-wg-add-peer and run
# as root; the preshared key arrives on stdin, so it never appears in
# arguments or process lists:
#   ... | ssh namuroh 'sudo namuroh-wg-add-peer NAME TUNNEL_IP PUBLIC_KEY'
# infra/client/wg-new-peer.sh installs it and does all of this.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "wg-add-peer.sh: run as root (sudo)" >&2; exit 1; }
[ $# -eq 3 ] || { echo "usage: wg-add-peer.sh NAME TUNNEL_IP PUBLIC_KEY (psk on stdin)" >&2; exit 2; }

name=$1 ip=$2 pub=$3
conf=/etc/wireguard/wg0.conf
[[ $name =~ ^[a-z0-9-]+$ ]] || { echo "bad name: $name" >&2; exit 2; }
[[ $ip =~ ^10\.89\.0\.([2-9]|[1-9][0-9]|1[0-9][0-9]|2[0-4][0-9]|25[0-4])$ ]] || { echo "bad tunnel ip: $ip" >&2; exit 2; }
[[ $pub =~ ^[A-Za-z0-9+/]{43}=$ ]] || { echo "bad public key" >&2; exit 2; }
psk=$(head -c 200)
[[ $psk =~ ^[A-Za-z0-9+/]{43}=$ ]] || { echo "bad preshared key on stdin" >&2; exit 2; }

umask 077
tmp=$(mktemp)
# Drop any earlier block for this name, public key or tunnel IP, then append.
awk -v name="$name" -v pub="$pub" -v ip="$ip/32" '
  function flush() { if (block != "" && !drop) printf "%s", block; block = ""; drop = 0 }
  /^\[/ { flush() }
  { block = block $0 "\n" }
  /^\[Peer\]/ { inpeer = 1 }
  inpeer && ($0 == "# " name || $0 == "PublicKey = " pub || $0 == "AllowedIPs = " ip) { drop = 1 }
  END { flush() }
' "$conf" >"$tmp"
printf '\n[Peer]\n# %s\nPublicKey = %s\nPresharedKey = %s\nAllowedIPs = %s/32\n' \
  "$name" "$pub" "$psk" "$ip" >>"$tmp"
unset psk
# Collapse runs of blank lines left by removed blocks.
cat -s "$tmp" >"$conf"
rm -f "$tmp"
chmod 600 "$conf"

wg syncconf wg0 <(wg-quick strip wg0)
echo "peer $name ($ip) is on wg0"
