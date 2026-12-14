#!/bin/sh
# Checks the signing key before anything is built or pushed (#91):
#   tools/release/check-key.sh PUBLIC_KEY
# COSIGN_PRIVATE_KEY must decrypt with COSIGN_PASSWORD, and be the private
# half of PUBLIC_KEY (deploy/cosign.pub on main), or the run stops here, in
# seconds, instead of failing to sign after pushing unsigned images.
set -eu
[ $# -eq 1 ] || { echo "usage: tools/release/check-key.sh PUBLIC_KEY" >&2; exit 2; }
HERE="$(cd "$(dirname "$0")" && pwd)"
[ -f "$1" ] || { echo "check-key.sh: no public key at $1" >&2; exit 2; }
: "${COSIGN_PRIVATE_KEY:?the private key}" "${COSIGN_PASSWORD:?the password for the key}"
work="$(mktemp -d)"
# shellcheck disable=SC2064 # expand now: the folder to remove is this one
trap "rm -rf '$work'" EXIT
# No registry is involved: an empty Docker config.
COSIGN_DOCKER_CONFIG="$work/docker"
mkdir -p "$COSIGN_DOCKER_CONFIG" && echo '{}' > "$COSIGN_DOCKER_CONFIG/config.json"
export COSIGN_DOCKER_CONFIG
# shellcheck source=tools/release/cosign.sh
. "$HERE/cosign.sh"

if ! cosign public-key --key env://COSIGN_PRIVATE_KEY > "$work/derived" 2> "$work/err"; then
  hint=""
  case "$COSIGN_PASSWORD" in
    *[[:space:]]) hint=" COSIGN_PASSWORD ends in a space or newline, which counts as part of it." ;;
  esac
  echo "check-key.sh: COSIGN_PRIVATE_KEY doesn't decrypt with COSIGN_PASSWORD.$hint" >&2
  echo "  Set both from exact bytes (tools/release/README.md). cosign said: $(tail -n 1 "$work/err")" >&2
  exit 1
fi
# Compare the keys' PEM, ignoring line endings and blank lines.
norm() { tr -d '\r' < "$1" | sed '/^[[:space:]]*$/d'; }
if [ "$(norm "$work/derived")" != "$(norm "$1")" ]; then
  echo "check-key.sh: COSIGN_PRIVATE_KEY isn't the private half of $1." >&2
  echo "  A new key pair needs its cosign.pub committed to main first." >&2
  exit 1
fi
echo "check-key.sh: the signing key decrypts and matches $1"
