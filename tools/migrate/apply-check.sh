#!/bin/sh
# Apply the repository's own migrations to a fresh Oracle Free, as CI does:
# everything with --count-ddl (#14), then once more, which must find nothing
# to apply. Each *_PASSWORD placeholder and each schema owner gets a random
# password, and DATA_TS is USERS; any other placeholder must be set as
# MIG_<NAME> in the environment. Needs only Docker.
set -eu
cd "$(dirname "$0")"
# MIGRATIONS overrides the folder, to try the script on another tree.
ROOT="$(cd "${MIGRATIONS:-../../migrations}" && pwd)"
. ./oracle.sh
trap oracle_cleanup EXIT INT TERM

random() { printf 'Pw1%s' "$(od -An -N10 -tx1 /dev/urandom | tr -d ' \n')"; }
{
  echo "MIG_DATA_TS=USERS"
  for dir in "$ROOT"/*/; do
    [ -d "$dir" ] || continue
    name="$(basename "$dir")"
    [ "$name" = _admin ] && continue
    echo "MIG_$(echo "$name" | tr '[:lower:]' '[:upper:]')_PASSWORD=$(random)"
  done
  for name in $(grep -rhoE '\{\{[A-Z][A-Z0-9_]*\}\}' "$ROOT" --include='*.sql' | tr -d '{}' | sort -u); do
    case "$name" in
      DATA_TS) ;;
      *_PASSWORD) echo "MIG_${name}=$(random)" ;;
      *)
        value="$(printenv "MIG_$name" || true)"
        if [ -z "$value" ]; then echo "set MIG_$name for the placeholder {{$name}}" >&2; exit 1; fi
        echo "MIG_${name}=$value" ;;
    esac
  done
} > "$ENV_FILE.mig"
trap 'oracle_cleanup; rm -f "$ENV_FILE.mig"' EXIT INT TERM

docker build -q -t "$RUN_ID" . >/dev/null
oracle_start
run() {
  docker run --rm --network "$RUN_ID" --env-file "$ENV_FILE" --env-file "$ENV_FILE.mig" \
    -v "$ROOT:/migrations:ro" "$RUN_ID" "$@" /migrations
}
run apply --count-ddl
again="$(run apply)"
echo "$again"
[ "$again" = "nothing to apply" ] || { echo "a second run applied something" >&2; exit 1; }
