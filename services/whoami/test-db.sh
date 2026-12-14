#!/bin/sh
# whoami's database tests (db_test.go) against a throwaway Oracle Free: the
# local stack's `db` and `migrate` (compose.yaml), as a Compose project of its
# own, so runs in parallel don't collide. The repository's migrations are
# applied first, so the tests sign in as svc_whoami_app with exactly the
# grants and profile production gives it. Removes everything afterward.
# Extra arguments go to the test binary, such as -test.run Pool. Needs only
# Docker.
set -eu
cd "$(dirname "$0")"
ROOT="$(cd ../.. && pwd)"
RUN_ID="whoami-db-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
ENV_FILE="$(mktemp)"
TEST_ENV="$(mktemp)"
compose() { docker compose --project-directory "$ROOT" -f "$ROOT/compose.yaml" -p "$RUN_ID" --env-file "$ENV_FILE" "$@"; }
cleanup() {
  compose down --volumes --remove-orphans --rmi local >/dev/null 2>&1 || true
  docker rmi -f "$RUN_ID" >/dev/null 2>&1 || true
  rm -f "$ENV_FILE" "$TEST_ENV"
  rm -rf "${ENV_FILE:?}.d"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

../../tools/stack.sh env "$ENV_FILE"
{
  sed -n 's/^ORACLE_PASSWORD=/ADMIN_PASSWORD=/p' "$ENV_FILE"
  sed -n 's/^SVC_WHOAMI_APP_PASSWORD=/DB_PASSWORD=/p' "$ENV_FILE"
  printf 'ADMIN_USER=system\nDB_DSN=(description=(address=(protocol=tcp)(host=db)(port=1521))(connect_data=(service_name=FREEPDB1)))\nDB_USER=svc_whoami_app\nDB_SCHEMA=svc_whoami\n'
} > "$TEST_ENV"
docker build -q --target test-db --build-context contract=../../contracts/whoami -t "$RUN_ID" . >/dev/null
compose build -q migrate
compose up -d --quiet-pull --wait db
compose run --rm -T migrate >/dev/null
docker run --rm --network "${RUN_ID}_default" --env-file "$TEST_ENV" "$RUN_ID" "$@"
