#!/bin/sh
# Builds dist/namuroh-stack.zip for upload to OCI Resource Manager, after
# checking formatting and validity in Docker (nothing installed on the host).
#   infra/package.sh          check, then build the zip
#   infra/package.sh --check  check only (CI)
set -eu
here=$(cd "$(dirname "$0")" && pwd -P)
root=$(dirname "$here")
# The version Resource Manager runs (versions.tf), pinned by digest.
tf="hashicorp/terraform:1.5.7@sha256:9fc0d70fb0f858b0af1fadfcf8b7510b1b61e8b35e7a4bb9ff39f7f6568c321d"

docker run --rm -v "$here":/w -w /w "$tf" fmt -check -diff
work=$(mktemp -d)
# shellcheck disable=SC2064 # expand now: the folder to remove is this one
trap "rm -rf '$work'" EXIT
cp "$here"/*.tf "$work"/
docker run --rm -v "$work":/w -w /w "$tf" init -backend=false -input=false >/dev/null
docker run --rm -v "$work":/w -w /w "$tf" validate
[ "${1:-}" = "--check" ] && exit 0

mkdir -p "$root/dist"
rm -f "$root/dist/namuroh-stack.zip"
# Only the .tf files: a lock file holds hashes for one platform, which
# Resource Manager (linux_amd64) may reject.
# Python's standard library, since not every machine has zip.
(cd "$here" && python3 -m zipfile -c "$root/dist/namuroh-stack.zip" ./*.tf)
echo "built $root/dist/namuroh-stack.zip"
