#!/usr/bin/env bash
# For each breaking change to the contract, regenerates the types and builds
# every language's unchanged code against them. Prints one line per build.
set -uo pipefail
cd "$(dirname "$0")"
mkdir -p out/contracts
first_error() {  # the first compiler or type-checker error in a build log
  grep -m1 -o -E '[a-z_/]+\.go:[0-9]+:[0-9]+: .*|error\[E[0-9]+\]: .*|error TS[0-9]+: .*|[a-z_]+\.py:[0-9]+: error: .*|contract\.[A-Za-z]+ is missing fields? .*' "$1" | head -1 | cut -c1-150
}
build() {  # build <lang> <target> <contract-dir> <label>
  local log; log=$(mktemp)
  if docker build --progress=plain --target "$2" --build-context contract="$3" "$1" >"$log" 2>&1; then
    printf '  %-5s %-6s builds\n' "$1" "$2"
  else
    printf '  %-5s %-6s FAILS: %s\n' "$1" "$2" "$(first_error "$log")"
  fi
  rm -f "$log"
}
for change in rename request-required response-required type-change; do
  dir="out/contracts/$change"
  python3 mutate.py "$change" "$dir"
  echo "== $change"
  for lang in go rust ts py; do build "$lang" build "$dir"; done
  [ "$change" = response-required ] && build go lint "$dir"
done
exit 0
