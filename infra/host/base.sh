#!/bin/bash
# Production VM's base setup (#126): packages, firewall, SSH hardening.
# Idempotent: safe to re-run. Run on the VM as root, from the Mac:
#   ssh namuroh 'sudo bash -s' < infra/host/base.sh
# Before WireGuard is up, over public SSH (infra/README.md, "Admin access"):
#   ssh -o HostName=<public_ip> namuroh 'sudo bash -s' < infra/host/base.sh
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "base.sh: run as root (sudo)" >&2; exit 1; }

# The stack's wireguard_port.
WG_PORT=${WG_PORT:-51820}

export DEBIAN_FRONTEND=noninteractive
apt_get() { apt-get -q -y -o Dpkg::Options::=--force-confold "$@"; }

echo "== packages"
apt_get update
apt_get full-upgrade
apt_get install --no-install-recommends wireguard-tools
# No job on a cloud VM: modem manager, desktop disk manager, NFS portmapper
# (rpcbind listens on port 111 by default).
apt_get purge modemmanager udisks2 rpcbind nfs-common
apt_get autoremove --purge

echo "== firewall: allow WireGuard on udp/$WG_PORT"
# OCI's Ubuntu images ship their own iptables rules (accept SSH, reject the
# rest) on top of the VCN's security list, so the port is opened here too.
# Port 22 stays open here: the security list alone closes it, so break-glass
# access needs only the stack's allow_public_ssh (ADR 0017).
rules=/etc/iptables/rules.v4
wg_rule="-A INPUT -p udp -m udp --dport $WG_PORT -j ACCEPT"
if ! grep -qx -- "$wg_rule" "$rules"; then
  sed -i "0,/^-A INPUT -j REJECT/s//$wg_rule\n&/" "$rules"
fi
if ! iptables -C INPUT -p udp -m udp --dport "$WG_PORT" -j ACCEPT 2>/dev/null; then
  reject_pos=$(iptables -S INPUT | grep -v '^-P' | grep -n -- '-j REJECT' | head -1 | cut -d: -f1)
  iptables -I INPUT "$reject_pos" -p udp -m udp --dport "$WG_PORT" -j ACCEPT
fi

echo "== sshd hardening"
# The first value wins in sshd_config.d, so 10- overrides the image's 60- file.
cat >/etc/ssh/sshd_config.d/10-namuroh.conf <<'EOF'
# namuroh: key-only logins, no root, no X11, post-quantum key exchange only.
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
X11Forwarding no
KexAlgorithms mlkem768x25519-sha256,sntrup761x25519-sha512,sntrup761x25519-sha512@openssh.com
EOF
sshd -t
systemctl reload ssh

echo "== done"
[ -f /var/run/reboot-required ] && echo "reboot required (new kernel or libraries)"
exit 0
