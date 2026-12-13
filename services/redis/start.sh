#!/bin/sh
# Starts Redis for the gateway (#30):
# - persistence: an append-only file in /data, synced every second, so a
#   restart of Redis or of the VM keeps everyone signed in; no RDB snapshots;
# - memory: capped at 128 MB; every key has a TTL, so under pressure the keys
#   nearest expiry go first (volatile-ttl);
# - access: no default user; one ACL user, `gateway`, limited to the
#   gateway's key prefixes and without dangerous commands.
# The password comes from REDIS_GATEWAY_PASSWORD_FILE (production: a file the
# deployer mounts, ADR 0013) or REDIS_GATEWAY_PASSWORD (the local stack).
set -eu
if [ -n "${REDIS_GATEWAY_PASSWORD_FILE:-}" ]; then
  password="$(cat "$REDIS_GATEWAY_PASSWORD_FILE")"
else
  password="${REDIS_GATEWAY_PASSWORD:?set REDIS_GATEWAY_PASSWORD or REDIS_GATEWAY_PASSWORD_FILE}"
fi
case "$password" in *[!A-Za-z0-9]*|"") echo "the password must be letters and digits" >&2; exit 1 ;; esac

acl="$(mktemp)"
chmod 600 "$acl"
cat > "$acl" <<ACL
user default off
user gateway on >$password ~login:* ~session:* ~sid:* ~token:* ~lock:* resetchannels +@all -@dangerous -@admin
ACL
chown redis:redis "$acl" /data 2>/dev/null || true

exec docker-entrypoint.sh redis-server \
  --appendonly yes --appendfsync everysec --save "" --dir /data \
  --maxmemory 128mb --maxmemory-policy volatile-ttl \
  --aclfile "$acl" --protected-mode yes --port 6379
