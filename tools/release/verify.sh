#!/bin/sh
# Verifies one image by digest before it is deployed (ADR 0011):
#   tools/release/verify.sh PUBLIC_KEY IMAGE@sha256:DIGEST [COMMIT]
# Exit 0 only when a signature by that key covers the digest and records
# ref=refs/heads/main (and, if given, that commit). Signatures are kept off
# the public log, so the log isn't checked (--insecure-ignore-tlog): the
# public key is the trust.
set -eu
[ $# -ge 2 ] && [ $# -le 3 ] || { echo "usage: tools/release/verify.sh PUBLIC_KEY IMAGE@sha256:DIGEST [COMMIT]" >&2; exit 2; }
HERE="$(cd "$(dirname "$0")" && pwd)"
case "$2" in *@sha256:*) ;; *) echo "verify.sh: verify a digest, not a tag: $2" >&2; exit 2 ;; esac
[ -f "$1" ] || { echo "verify.sh: no public key at $1" >&2; exit 2; }
KEY_DIR="$(cd "$(dirname "$1")" && pwd)"
KEY_NAME="$(basename "$1")"
# shellcheck source=tools/release/cosign.sh
. "$HERE/cosign.sh"
# shellcheck disable=SC2086 # the flags are words
cosign verify --key "/key/$KEY_NAME" --insecure-ignore-tlog=true ${COSIGN_REGISTRY_FLAGS:-} \
  -a ref=refs/heads/main ${3:+-a "commit=$3"} "$2" > /dev/null
echo "verified: $2"
