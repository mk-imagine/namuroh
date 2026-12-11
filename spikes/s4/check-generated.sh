#!/usr/bin/env bash
# Fails when a committed copy of the generated code differs from what the
# pinned generators make from the contract now. Generation always reruns
# (no build cache for the gen stage), so this also checks they're repeatable.
#   ./check-generated.sh [contract-dir]          check
#   ./check-generated.sh --write [contract-dir]  update the committed copies
set -euo pipefail
cd "$(dirname "$0")"
write=0
if [ "${1:-}" = "--write" ]; then write=1; shift; fi
contract="${1:-contract}"
committed() {  # the committed copy of each language's generated code
  case "$1" in go) echo go/contract/contract.go ;; rust) echo rust/src/contract.rs ;;
    ts) echo ts/gen/contract.ts ;; py) echo py/contract.py ;; esac
}
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
stale=0
for lang in go rust ts py; do
  docker build -q --no-cache-filter gen --target gen-out --build-context contract="$contract" \
    -o type=local,dest="$tmp/$lang" "$lang" >/dev/null
  fresh="$tmp/$lang/$(basename "$(committed $lang)")"
  if [ "$write" = 1 ]; then
    mkdir -p "$(dirname "$(committed $lang)")"; cp "$fresh" "$(committed $lang)"; echo "wrote $(committed $lang)"
  elif diff -q "$fresh" "$(committed $lang)" >/dev/null 2>&1; then
    echo "ok    $lang: $(committed $lang) matches the contract"
  else
    echo "STALE $lang: $(committed $lang) differs from what the contract generates ($(diff "$fresh" "$(committed $lang)" 2>/dev/null | grep -c '^[<>]' || true) lines)"
    stale=1
  fi
done
exit $stale
