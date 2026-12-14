#!/bin/sh
# cosign, pinned by digest, in Docker (nothing installed on the host), with
# the registry credentials of the caller's Docker config, read-only
# (COSIGN_DOCKER_CONFIG picks another one, leaving the docker command's own).
# Shared by sign.sh and verify.sh. COSIGN_NETWORK picks a Docker network
# (the test's, which has no internet); COSIGN_REGISTRY_FLAGS adds flags such
# as --allow-http-registry (the test's registry only).
COSIGN_IMAGE="ghcr.io/sigstore/cosign/cosign:v3.1.6@sha256:7d08ec40d6f6fd9ced81a498c367ee6d4dd90d73218f58a791f78661bdbef769"
# Run containers as whoever owns the caller's files, so they can read the
# Docker config and keys, and what they write stays deletable: under rootless
# Docker that is container root (it maps to the caller); under rootful Docker
# (CI's runners) it is the caller's own user ID.
if docker info -f '{{println .SecurityOptions}}' 2>/dev/null | grep -q rootless; then
  AS_CALLER="0:0"
else
  AS_CALLER="$(id -u):$(id -g)"
fi
cosign() {
  docker run --rm -i --user "$AS_CALLER" -e HOME=/tmp \
    ${COSIGN_NETWORK:+--network "$COSIGN_NETWORK"} \
    -e DOCKER_CONFIG=/docker-config \
    -v "${COSIGN_DOCKER_CONFIG:-${DOCKER_CONFIG:-$HOME/.docker}}:/docker-config:ro" \
    -e COSIGN_PRIVATE_KEY -e COSIGN_PASSWORD \
    -v "$HERE:/release:ro" ${KEY_DIR:+-v "$KEY_DIR:/key:ro"} \
    "$COSIGN_IMAGE" "$@"
}
