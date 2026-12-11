#!/usr/bin/env bash
# Does each driver hand its DRCP session back between requests? Each driver runs as its own
# throwaway user capped at 2 sessions: it makes 2 requests at once, then idles with its pool
# open. Meanwhile a second client makes 2 requests as the same user and connection class.
# If the driver handed its sessions back, they are reused; if it still holds them, the
# second client gets ORA-02391.
set -u
cd "$(dirname "$0")"
run() { docker compose run --rm "$@" 2>&1 | grep -v -E "^ ?(Container|Network)"; }
DRCP_PASSWORD="S6a$(openssl rand -hex 10)x9Z"; export DRCP_PASSWORD
docker compose build -q py go rust node 2>&1 | tail -3
run py setup
trap 'run py teardown' EXIT
for d in py:S6_PY: py:S6_PYB:TRANSACTION go:S6_GO: rust:S6_RUST: node:S6_NODE: node:S6_NODEB:TRANSACTION; do
  IFS=: read -r svc DRCP_USER DRCP_BOUNDARY <<< "$d"; export DRCP_USER DRCP_BOUNDARY
  echo "=== $svc${DRCP_BOUNDARY:+, POOL_BOUNDARY=$DRCP_BOUNDARY}"
  out=$(mktemp)
  if [ "$svc" = py ]; then run py idle-pool > "$out" & else run "$svc" > "$out" & fi
  pid=$!
  for i in $(seq 1 120); do grep -q -E "IDLE|error" "$out" && break; sleep 1; done
  sed '/IDLE/,$d' "$out"
  if grep -q IDLE "$out"; then
    run py who "the driver idle"
    DRCP_BOUNDARY= run py requests 2 --hold 2
    run py who "after the cross-check"
  fi
  wait $pid
  sed -n '/IDLE/,$p' "$out" | grep -v IDLE
  rm -f "$out"
done
