#!/bin/sh
# The local stack in compose.yaml (#84), the same on the Mac, on namurim and in CI.
#
#   tools/stack.sh up         start it from empty, then apply the migrations
#   tools/stack.sh down       stop it and delete everything it held
#   tools/stack.sh env FILE   add to FILE a random password for each *_PASSWORD
#                             compose.yaml uses and FILE lacks
#
# `up` writes .env at the repository's root (gitignored), adding passwords
# compose.yaml has gained and keeping the ones already there. Needs only Docker.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

write_env() {
  ( umask 077; touch "$1" )
  grep -oE '\$\{[A-Z][A-Z0-9_]*_PASSWORD' "$ROOT/compose.yaml" | cut -c3- | sort -u |
    while read -r name; do
      grep -q "^$name=" "$1" ||
        printf '%s=Pw1%s\n' "$name" "$(od -An -N10 -tx1 /dev/urandom | tr -d ' \n')" >> "$1"
    done
}

compose() { docker compose --project-directory "$ROOT" -f "$ROOT/compose.yaml" "$@"; }

case "${1:-}" in
  env)
    [ $# -eq 2 ] || { echo "usage: tools/stack.sh env FILE" >&2; exit 2; }
    write_env "$2" ;;
  up)
    write_env "$ROOT/.env"
    compose down --volumes --remove-orphans
    compose build
    compose up -d --wait db
    compose run --rm migrate
    echo "Oracle Free: 127.0.0.1:$(compose port db 1521 | cut -d: -f2), service FREEPDB1"
    echo "  (SYSTEM's password is ORACLE_PASSWORD in .env)" ;;
  down)
    compose down --volumes --remove-orphans ;;
  *)
    echo "usage: tools/stack.sh up | down | env FILE" >&2
    exit 2 ;;
esac
