#!/bin/sh
# The last release record (ADR 0011, #92), for the release workflow:
#   tools/release/last-record.sh REGISTRY PUBLIC_KEY
# prints, for $GITHUB_OUTPUT, previous=<REGISTRY>/namuroh-release@sha256:...
# and commit=<the commit it recorded>. With no record, or one that doesn't
# verify against PUBLIC_KEY (say, after a key rotation), it prints
# previous=none and commit=none, with a warning: the run then releases every
# image and writes a fresh record, which is always safe, only slower.
set -eu
[ $# -eq 2 ] || { echo "usage: tools/release/last-record.sh REGISTRY PUBLIC_KEY" >&2; exit 2; }
HERE="$(cd "$(dirname "$0")" && pwd)"
REGISTRY="$1"; KEY="$2"
# shellcheck source=tools/release/crane.sh
. "$HERE/crane.sh"
none() { echo "last-record.sh: warning: $1; releasing every image" >&2; echo previous=none; echo commit=none; exit 0; }

digest="$(crane digest "$REGISTRY/namuroh-release:main" 2>/dev/null)" || none "no release record found"
ref="$REGISTRY/namuroh-release@$digest"
"$HERE/verify.sh" "$KEY" "$ref" >/dev/null 2>&1 || none "the last record, $ref, doesn't verify"
commit="$(crane export "$ref" - | tar -xOf - release.json | python3 -I -c 'import json, sys; print(json.load(sys.stdin)["commit"])')" \
  || none "the last record, $ref, holds no readable release.json"
echo "previous=$ref"
echo "commit=$commit"
