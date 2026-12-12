#!/bin/sh
# Run the runner's tests: build the test image, start a throwaway Oracle Free,
# run pytest against it, then remove everything. Names are unique per run, so
# runs in parallel (agents on one machine) don't collide. Needs only Docker.
# Extra arguments go to pytest, such as -k lock.
set -eu
cd "$(dirname "$0")"
ORACLE_IMAGE=gvenzl/oracle-free:23.26.4-slim-faststart@sha256:cebd977833411a42170777d8e9ccf616a028a2bb137ae96498354ab6c7510268
RUN_ID="migrate-test-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
ENV_FILE="$(mktemp)"
cleanup() {
  docker rm -f "$RUN_ID-db" >/dev/null 2>&1 || true
  docker network rm "$RUN_ID" >/dev/null 2>&1 || true
  rm -f "$ENV_FILE"
}
trap cleanup EXIT INT TERM

PASSWORD="Pw1$(od -An -N10 -tx1 /dev/urandom | tr -d ' \n')"
printf 'ORACLE_PASSWORD=%s\nADMIN_PASSWORD=%s\nADMIN_USER=system\nDB_DSN=%s-db:1521/FREEPDB1\nDATA_TS=USERS\n' \
  "$PASSWORD" "$PASSWORD" "$RUN_ID" > "$ENV_FILE"

docker build -q --target test -t "$RUN_ID" . >/dev/null
docker network create "$RUN_ID" >/dev/null
docker run -d --name "$RUN_ID-db" --network "$RUN_ID" --env-file "$ENV_FILE" "$ORACLE_IMAGE" >/dev/null
i=0
until docker logs "$RUN_ID-db" 2>&1 | grep -q "DATABASE IS READY TO USE"; do
  i=$((i + 1))
  if [ "$i" -gt 120 ]; then echo "Oracle Free didn't start in 10 minutes" >&2; docker logs --tail 30 "$RUN_ID-db" >&2; exit 1; fi
  sleep 5
done
status=0
docker run --rm --network "$RUN_ID" --env-file "$ENV_FILE" "$RUN_ID" -q --tb=short tests "$@" || status=$?
docker rmi -f "$RUN_ID" >/dev/null 2>&1 || true
exit "$status"
