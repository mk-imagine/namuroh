#!/bin/sh
# Tests the contracts check: it passes on the repository, and fails on copies
# of it broken in each way it guards against. Needs only Docker.
set -eu
cd "$(dirname "$0")"
ROOT="$(cd ../.. && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "${TMP:?}"' EXIT
trap 'exit 130' INT TERM
fails=0

# A fresh copy of contracts/ and services/ to break.
fresh() {
  rm -rf "${TMP:?}/c" "${TMP:?}/s"
  cp -R "$ROOT/contracts" "$TMP/c"
  cp -R "$ROOT/services" "$TMP/s"
}
# expect pass|fail TEXT DESCRIPTION: runs the check on the copy; a failure
# must print TEXT.
expect() {
  if CONTRACTS="$TMP/c" SERVICES="$TMP/s" ./check.sh > "$TMP/out" 2>&1; then got=pass; else got=fail; fi
  if [ "$got" = "$1" ] && grep -q -- "$2" "$TMP/out"; then
    echo "PASS $3"
  else
    echo "FAIL $3 (the check: $got; expected $1 with \"$2\")"
    sed 's/^/    /' "$TMP/out"
    fails=1
  fi
}
edit() {  # edit FILE PYTHON: rewrite FILE's text s with a Python expression
  docker run --rm --network none -v "$(dirname "$1"):/f" python:3.14-slim-trixie@sha256:38252129834048ebaf378a26f982717f92dc6328708291e8638eb3d9c5940e58 \
    python3 -c "import sys; p='/f/$(basename "$1")'; s=open(p).read(); n=$2; assert n != s, 'no change'; open(p,'w').write(n)"
}

fresh
expect pass "ok      services/whoami/contract/contract.go" "the repository passes"

fresh
edit "$TMP/c/whoami/contract.json" "s.replace('\"text\": { \"type\": \"string\", \"minLength\": 1, \"maxLength\": 1000 },', '\"text\": { \"type\": \"string\", \"minLength\": 1, \"maxLength\": 1000 },\n        \"pinned\": { \"type\": \"boolean\" },', 1)"
expect fail "STALE   services/whoami/contract/contract.go" "an optional field added, the types not regenerated"

fresh
edit "$TMP/c/whoami/openapi.yaml" "s.replace('contract.json#/\$defs/Me', 'contract.json#/\$defs/Mee')"
expect fail "INVALID whoami: openapi.yaml" "openapi.yaml points at a shape that doesn't exist"

fresh
edit "$TMP/c/whoami/contract.json" "s.replace('#/\$defs/Note\"', '#/\$defs/Nte\"')"
expect fail "INVALID whoami: contract.json: \$ref to nothing" "contract.json points at a shape that doesn't exist"

fresh
edit "$TMP/c/whoami/contract.json" "s.replace('\"type\": \"integer\"', '\"type\": \"int\"')"
expect fail "INVALID whoami: contract.json: .int. is not valid" "contract.json breaks the 2020-12 meta-schema"

fresh
edit "$TMP/c/whoami/contract.json" "s.replace('\"maxLength\": 1000 }', '\"maxLength\": 1000, \"format\": \"hostname\" }', 1)"
expect fail "STRICT  whoami: contract.json: unknown format \"hostname\"" "contract.json uses a format the TypeScript services don't register (Ajv's strict mode)"

fresh
edit "$TMP/s/whoami/Dockerfile" "s.replace('golang:1.27-trixie@sha256:0927a69e8e51ee2a7c8a9eebd81faf0dc9b363f3192a7e84f8c9b41635565f3c', 'golang:1.27-trixie')"
expect fail "UNPINNED services/whoami/Dockerfile: golang:1.27-trixie" "a generator image pinned by tag alone"

fresh
rm "$TMP/s/whoami/contract/contract.go"
expect fail "MISSING services/whoami/contract/contract.go" "the generated code not committed"

exit "$fails"
