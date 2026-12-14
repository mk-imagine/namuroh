#!/bin/sh
# crane, pinned by digest, in Docker (nothing installed on the host), run
# like cosign.sh: as whoever owns the caller's files, with the same registry
# credentials (COSIGN_DOCKER_CONFIG, else the caller's own, read-only) and
# Docker network (COSIGN_NETWORK). CRANE_WORK mounts a folder at /work, for
# files crane reads or writes; CRANE_FLAGS adds flags such as --insecure
# (the test's plain-HTTP registry only). Shared by the record scripts and
# the deployer.
CRANE_IMAGE="gcr.io/go-containerregistry/crane:v0.22.1@sha256:1f968817b95790bed063f71175aa6b8ff879fa17064020415f3e18bb6e6a36e1"
# shellcheck source=tools/release/cosign.sh
. "$HERE/cosign.sh"
crane() {
  _sub="$1"; shift
  # shellcheck disable=SC2086 # the flags are words
  docker run --rm -i --user "$AS_CALLER" -e HOME=/tmp \
    ${COSIGN_NETWORK:+--network "$COSIGN_NETWORK"} \
    -e DOCKER_CONFIG=/docker-config \
    -v "${COSIGN_DOCKER_CONFIG:-${DOCKER_CONFIG:-$HOME/.docker}}:/docker-config:ro" \
    ${CRANE_WORK:+-v "$CRANE_WORK:/work"} \
    "$CRANE_IMAGE" "$_sub" ${CRANE_FLAGS:-} "$@"
}
