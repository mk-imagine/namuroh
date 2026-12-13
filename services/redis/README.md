# redis

Redis for the gateway (ADR 0006, #30): sign-in state, sessions, refresh tokens and per-service tokens. The stock image plus `start.sh`:

- **Persistence:** an append-only file in `/data`, synced every second, so a restart of Redis or of the VM keeps everyone signed in. No RDB snapshots. Locally `/data` is a named volume; in production it lives on the data volume (Stage 0, #68).
- **Memory:** 128 MB. Every key the gateway writes has a TTL, so under pressure Redis drops the keys nearest expiry first (`volatile-ttl`); a dropped session means one more sign-in, not an error.
- **Access:** the default user is off. One ACL user, `gateway`, may use only the gateway's key prefixes (`login:`, `session:`, `sid:`, `token:`, `lock:`), and no `@dangerous` or `@admin` commands. Its password comes from `REDIS_GATEWAY_PASSWORD_FILE`, a file the deployer mounts in production (ADR 0013), or `REDIS_GATEWAY_PASSWORD` in the local stack.

Redis holds refresh tokens, which are credentials: it must never be reachable from outside the VM's container network (ADR 0006). The compose files publish no port for it.
