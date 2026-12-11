#!/usr/bin/env bash
# S3: start everything, then run the end-to-end test with the gateway in each
# token mode. Run from spikes/s3. Exit 0 only if both runs pass.
set -euo pipefail
mkdir -p out
# From an empty database each time, so the stand-in sign-in is a first one.
# The database container keeps no volume, so down deletes it.
docker compose down --remove-orphans
docker compose up -d --wait db redis
docker compose run --rm --build migrate
docker compose up -d --build --wait keycloak
TOKEN_MODE=shared docker compose up -d --build --force-recreate gateway svc-a svc-b svc-c
docker compose run --rm test shared 2>&1 | tee out/test-shared.txt
docker compose logs gateway --no-log-prefix > out/gateway-shared.log 2>&1
TOKEN_MODE=exchange docker compose up -d --force-recreate gateway
docker compose run --rm test exchange 2>&1 | tee out/test-exchange.txt
docker compose logs gateway --no-log-prefix > out/gateway-exchange.log 2>&1
