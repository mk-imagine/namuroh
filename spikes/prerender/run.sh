#!/bin/sh
# The spike (#195): the pages stand-in, the renderer and the app's server as
# a Compose project of its own, then test_prerender.py in tools/browser's
# image, phase by phase:
#   a      release v1: publish, preview, hydration, in-app moves, slashes,
#          reserved slugs, a deleted page
#   stale  a stale file on the volume, removed by a rebuild
#   down   the renderer stopped: publishing still saves
#   up     the renderer started: its first rebuild repairs the file
#   b      the app's server redeployed as v2, the renderer still v1
#   c      the renderer redeployed as v2
# Needs only Docker. KEEP=1 leaves the project up; KEEP_ASSETS=0 is a mutation.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
RUN_ID="prerender-spike-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
compose() { docker compose --project-directory "$HERE" -f "$HERE/compose.yaml" -p "$RUN_ID" "$@"; }
# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() {
  [ -n "${KEEP:-}" ] && return
  compose down --volumes --remove-orphans >/dev/null 2>&1 || true
  docker rmi -f "$RUN_ID" prerender-spike-app:v1 prerender-spike-app:v2 \
    prerender-spike-render:v1 prerender-spike-render:v2 >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM

phase() {
  echo "--- phase $1"
  docker run --rm --network "${RUN_ID}_default" -v "$HERE/test_prerender.py:/spike/test_prerender.py:ro" \
    -e SITE=http://namuroh.test:8080 -e PAGES=http://pages:8080 -e RENDER=http://render:8080 -e OLD_ASSET="${OLD_ASSET:-}" \
    "$RUN_ID" -vv --rootdir /spike /spike/test_prerender.py -k "test_$1_"
}

docker build -q -t "$RUN_ID" "$ROOT/tools/browser" >/dev/null
RELEASE=v1 compose build -q
RELEASE=v2 compose build -q
export RELEASE=v1
compose up -d --quiet-pull --wait pages render app 2>/dev/null

phase a
compose exec -T render cp /published/pages/cv.html /published/pages/stale.html
phase stale
compose stop render 2>/dev/null
phase down
compose up -d --wait render 2>/dev/null
phase up

OLD_ASSET=$(compose exec -T app wget -qO- http://127.0.0.1:8080/ | sed -n 's|.*src="\(/assets/[^"]*\.js\)".*|\1|p')
export OLD_ASSET
echo "v1's script: $OLD_ASSET"
# The new app's server first: the files on the volume still name v1's script.
RELEASE=v2 compose up -d --wait --no-deps app 2>/dev/null
phase b
RELEASE=v2 compose up -d --wait --no-deps render 2>/dev/null
phase c
