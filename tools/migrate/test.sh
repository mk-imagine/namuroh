#!/bin/sh
# Run the runner's tests: build the test image, start a throwaway Oracle Free,
# run pytest against it, then remove everything. Needs only Docker.
# Extra arguments go to pytest, such as -k lock.
set -eu
cd "$(dirname "$0")"
. ./oracle.sh
trap oracle_cleanup EXIT INT TERM

docker build -q --target test -t "$RUN_ID" . >/dev/null
oracle_start
docker run --rm --network "$RUN_ID" --env-file "$ENV_FILE" "$RUN_ID" -q --tb=short tests "$@"
