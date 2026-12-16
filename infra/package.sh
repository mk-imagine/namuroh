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

docker run --rm -v "$here":/w:ro -w /w "$tf" fmt -check -diff
# OCI reads {{...}} in an alarm's body as one of its own dynamic variables,
# and refuses the alarm at apply when it isn't one (#24): validate can't see it.
if grep -n '^[[:space:]]*body[[:space:]]*=.*{{' "$here"/*.tf >&2; then
  echo "package.sh: an alarm's body above holds {{, which OCI reads as a dynamic variable" >&2
  exit 1
fi
# init and validate inside the container's own filesystem, from a read-only
# mount: nothing is written to the host, so nothing is left owned by the
# container's root for the host to fail to delete (as on CI's runners).
docker run --rm -v "$here":/src:ro --entrypoint sh "$tf" -c \
  'mkdir /w && cp /src/*.tf /w/ && cd /w && terraform init -backend=false -input=false >/dev/null && terraform validate'
[ "${1:-}" = "--check" ] && exit 0

mkdir -p "$root/dist"
rm -f "$root/dist/namuroh-stack.zip"
# Only the .tf files: a lock file holds hashes for one platform, which
# Resource Manager (linux_amd64) may reject.
# Python's standard library, since not every machine has zip.
(cd "$here" && python3 -m zipfile -c "$root/dist/namuroh-stack.zip" ./*.tf)
echo "built $root/dist/namuroh-stack.zip"
