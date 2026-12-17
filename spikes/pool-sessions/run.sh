#!/bin/sh
# The spike end to end (#193): a fresh Oracle Free, the throwaway users, each
# driver's experiments side by side (each as its own user), then the full
# database and DRCP one at a time. Output: results/*.jsonl. Needs only Docker.
set -eu
cd "$(dirname "$0")"
c() { docker compose --profile run "$@"; }
mkdir -p results
c down --volumes --remove-orphans
c build
c up -d --wait db
c run --rm py setup | tee results/setup.jsonl
c run --rm py run > results/py.jsonl &
c run --rm node run > results/node.jsonl &
wait
c run --rm py full | tee results/py-full.jsonl
c run --rm node full | tee results/node-full.jsonl
c run --rm py drcp | tee results/py-drcp.jsonl
c run --rm node drcp | tee results/node-drcp.jsonl
# A second client as the same user, once the first has closed its pool
c run --rm py drcp | tee results/py-drcp-again.jsonl
c down --volumes --remove-orphans
