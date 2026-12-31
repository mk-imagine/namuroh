#!/bin/sh
# The local stack in compose.yaml (#84), the same on the Mac, on namurim and in CI.
#
#   tools/stack.sh up         start it from empty: the database, the migrations,
#                             the local fixtures (tools/fixtures/), Keycloak's
#                             owner run, Keycloak and its realm, then whoami,
#                             pages, quake watch, the lottery calculator,
#                             each with its stand-in feed, the app, Caddy,
#                             Redis, the gateway and the renderer
#   tools/stack.sh down       stop it and delete everything it held
#   tools/stack.sh env FILE   add to FILE a random value for each *_PASSWORD and
#                             *_SECRET compose.yaml uses and FILE lacks, and
#                             write each secret it mounts as a file in FILE.d/
#
# `up` writes .env at the repository's root (gitignored), adding passwords
# compose.yaml has gained and keeping the ones already there, and the secret
# files in .env.d/ (ADR 0013): SECRETS_DIR in FILE names that folder. Each
# file is readable (0444), so a container's own user can read what's mounted
# into it, inside a folder only this user can open (0700). Needs only Docker.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

# The secrets compose.yaml mounts as files, by name: oracle_password, ...
secret_names() { grep -oE '\$\{SECRETS_DIR[^}]*\}/[a-z][a-z0-9_]*' "$ROOT/compose.yaml" | sed 's#.*}/##' | sort -u; }

write_env() {
  ( umask 077; touch "$1" )
  { grep -oE '\$\{[A-Z][A-Z0-9_]*_(PASSWORD|SECRET)' "$ROOT/compose.yaml" | cut -c3-
    secret_names | tr '[:lower:]' '[:upper:]'; } | sort -u |
    while read -r name; do
      grep -q "^$name=" "$1" ||
        printf '%s=Pw1%s\n' "$name" "$(od -An -N10 -tx1 /dev/urandom | tr -d ' \n')" >> "$1"
    done
  dir="$(cd "$(dirname "$1")" && pwd)/$(basename "$1").d"
  ( umask 077; mkdir -p "$dir" )
  chmod 700 "$dir"
  secret_names | while read -r name; do
    rm -f "$dir/$name"
    sed -n "s/^$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]')=//p" "$1" | tr -d '\n' > "$dir/$name"
    chmod 444 "$dir/$name"
  done
  grep -q '^SECRETS_DIR=' "$1" || echo "SECRETS_DIR=$dir" >> "$1"
}

compose() { docker compose --project-directory "$ROOT" -f "$ROOT/compose.yaml" "$@"; }

case "${1:-}" in
  env)
    [ $# -eq 2 ] || { echo "usage: tools/stack.sh env FILE" >&2; exit 2; }
    write_env "$2" ;;
  up)
    write_env "$ROOT/.env"
    compose --profile deploy down --volumes --remove-orphans
    compose --profile deploy build
    compose up -d --wait db
    compose run --rm migrate
    compose run --rm fixtures
    compose --profile deploy run --rm keycloak-owner
    compose up -d --wait keycloak
    compose --profile deploy run --rm keycloak-config
    compose up -d whoami pages quakes-feed quakes lottery
    compose up -d --wait app proxy
    compose --profile deploy run --rm proxy-ca
    compose up -d --wait redis gateway app-render
    echo "Oracle Free: 127.0.0.1:$(compose port db 1521 | cut -d: -f2), service FREEPDB1"
    echo "  (SYSTEM's password is ORACLE_PASSWORD in .env)"
    echo "Inside the stack's network, through Caddy: https://namuroh.test (the app and the gateway) and" \
      "https://auth.namuroh.test (Keycloak), certificates from Caddy's own CA" ;;
  down)
    compose --profile deploy down --volumes --remove-orphans ;;
  *)
    echo "usage: tools/stack.sh up | down | env FILE" >&2
    exit 2 ;;
esac
