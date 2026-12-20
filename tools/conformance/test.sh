#!/bin/sh
# The conformance suite's own tests (#218): how it reads a contract's
# responses, default and ranges included, and checks an answer against them.
# Offline, in the suite's own image, against tests/fixture/, a contract made
# for them; no service runs.
#   tools/conformance/test.sh [pytest arguments]
# Needs only Docker.
set -eu
cd "$(dirname "$0")"
RUN_ID="conformance-test-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
cleanup() {
  docker rmi -f "$RUN_ID" >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM

docker build -q -t "$RUN_ID" . >/dev/null
docker run --rm --network none -v "$PWD/tests:/tests:ro" --entrypoint python "$RUN_ID" \
  -m pytest -p no:cacheprovider -q --tb=short -rf /tests "$@"
