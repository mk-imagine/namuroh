#!/bin/sh
# Run the runner's tests against a throwaway Oracle Free: the local stack's
# `db` (compose.yaml), as a Compose project of its own, so runs in parallel
# don't collide. Removes everything afterward. Needs only Docker.
# Extra arguments go to pytest, such as -k lock.
set -eu
cd "$(dirname "$0")"
ROOT="$(cd ../.. && pwd)"
RUN_ID="migrate-test-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
ENV_FILE="$(mktemp)"
TEST_ENV="$(mktemp)"
compose() { docker compose --project-directory "$ROOT" -f "$ROOT/compose.yaml" -p "$RUN_ID" --env-file "$ENV_FILE" "$@"; }
cleanup() {
  compose down --volumes --remove-orphans >/dev/null 2>&1 || true
  docker rmi -f "$RUN_ID" >/dev/null 2>&1 || true
  rm -f "$ENV_FILE" "$TEST_ENV"
  rm -rf "${ENV_FILE:?}.d"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

../stack.sh env "$ENV_FILE"
{
  sed -n 's/^ORACLE_PASSWORD=/ADMIN_PASSWORD=/p' "$ENV_FILE"
  printf 'ADMIN_USER=system\nDB_DSN=(description=(address=(protocol=tcp)(host=db)(port=1521))(connect_data=(service_name=FREEPDB1)))\nDATA_TS=USERS\n'
} > "$TEST_ENV"
docker build -q --target test --build-context migrations=../../migrations -t "$RUN_ID" . >/dev/null
compose up -d --quiet-pull --wait db
docker run --rm --network "${RUN_ID}_default" --env-file "$TEST_ENV" "$RUN_ID" -q --tb=short tests "$@"
