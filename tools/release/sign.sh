#!/bin/sh
# Signs one released image by digest (ADR 0011):
#   tools/release/sign.sh IMAGE@sha256:DIGEST COMMIT REF
# with the private key and its password in COSIGN_PRIVATE_KEY and
# COSIGN_PASSWORD (the release environment's secrets). The signature records
# the commit and the ref (refs/heads/main) as annotations, which verify.sh
# checks. It goes to the registry beside the image; the signing config is
# empty, so nothing reaches Sigstore's public log.
set -eu
[ $# -eq 3 ] || { echo "usage: tools/release/sign.sh IMAGE@sha256:DIGEST COMMIT REF" >&2; exit 2; }
HERE="$(cd "$(dirname "$0")" && pwd)"
case "$1" in *@sha256:*) ;; *) echo "sign.sh: sign a digest, not a tag: $1" >&2; exit 2 ;; esac
: "${COSIGN_PRIVATE_KEY:?the private key}" "${COSIGN_PASSWORD:?the password for the key}"
# shellcheck source=tools/release/cosign.sh
. "$HERE/cosign.sh"
# shellcheck disable=SC2086 # the flags are words
cosign sign --yes --key env://COSIGN_PRIVATE_KEY --signing-config /release/signing-config.json \
  ${COSIGN_REGISTRY_FLAGS:-} -a "commit=$2" -a "ref=$3" "$1"
