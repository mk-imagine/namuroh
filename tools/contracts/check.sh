#!/bin/sh
# The contracts check (ADR 0008, #85), the same locally and in CI:
#   1. every contract under contracts/ is valid (validate.py), and compiles
#      under Ajv's strict mode, as the TypeScript services load it (ajv/,
#      ADR 0008, rule 3);
#   2. every image the check builds is pinned by digest (#41), since the
#      generators and their formatters shape the generated code;
#   3. each service's committed generated code matches what its pinned
#      generator makes from its contract now. Generation always reruns, so
#      this also checks that it repeats.
#
#   tools/contracts/check.sh           check
#   tools/contracts/check.sh --write   update the committed generated code
#
# A service generates types when its Dockerfile has a gen-out stage; its
# contract is contracts/<service>. CONTRACTS and SERVICES (absolute paths)
# check other trees, for tests. Needs only Docker.
set -eu
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
CONTRACTS="${CONTRACTS:-$ROOT/contracts}"
SERVICES="${SERVICES:-$ROOT/services}"
write=0
case "${1:-}" in
  --write) write=1 ;;
  "") ;;
  *) echo "usage: tools/contracts/check.sh [--write]" >&2; exit 2 ;;
esac
RUN_ID="contracts-check-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
TMP="$(mktemp -d)"
# shellcheck disable=SC2329 # called by the EXIT trap; shellcheck 0.11 misses that when a script ends in exit "$var"
cleanup() {
  docker rmi -f "$RUN_ID" "$RUN_ID-ajv" >/dev/null 2>&1 || true
  rm -rf "${TMP:?}"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
failed=0

echo "== The contracts are valid"
docker build -q -t "$RUN_ID" "$ROOT/tools/contracts" >/dev/null
docker run --rm --network none -v "$CONTRACTS:/contracts:ro" "$RUN_ID" || failed=1

# Ajv is JavaScript, so its check runs in a Node image of its own beside the
# Python validator's, in this same step.
echo "== The contracts compile under Ajv's strict mode"
docker build -q -t "$RUN_ID-ajv" "$ROOT/tools/contracts/ajv" >/dev/null
docker run --rm --network none -v "$CONTRACTS:/contracts:ro" "$RUN_ID-ajv" || failed=1

# Prints each image a Dockerfile pulls by tag alone: every FROM that isn't
# scratch or an earlier stage, and any # syntax= line, needs @sha256.
unpinned() {
  awk '
    tolower($1) == "#" && $2 ~ /^syntax=/ && $2 !~ /@sha256:/ { print $2 }
    tolower($1) == "from" {
      image = ""; stage = ""
      for (i = 2; i <= NF; i++) {
        if ($i ~ /^--/) continue
        if (image == "") { image = $i; continue }
        if (tolower($i) == "as" && i < NF) { stage = tolower($(i + 1)); break }
      }
      if (image != "scratch" && !(tolower(image) in stages) && image !~ /@sha256:[0-9a-f]{64}$/) print image
      if (stage != "") stages[stage] = 1
    }' "$1"
}

echo "== The images are pinned by digest"
for dockerfile in "$ROOT/tools/contracts/Dockerfile" "$ROOT/tools/contracts/ajv/Dockerfile" "$SERVICES"/*/Dockerfile; do
  [ -f "$dockerfile" ] || continue
  case "$dockerfile" in
    "$SERVICES"/*) name="services/$(basename "$(dirname "$dockerfile")")/Dockerfile" ;;
    *) name="${dockerfile#"$ROOT"/}" ;;
  esac
  bad="$(unpinned "$dockerfile")"
  if [ -n "$bad" ]; then
    echo "UNPINNED $name: $(echo "$bad" | tr '\n' ' ')"
    failed=1
  else
    echo "ok       $name"
  fi
done

echo "== The committed generated code is current"
for dir in "$SERVICES"/*/; do
  service="$(basename "$dir")"
  grep -qiE '^FROM .* AS gen-out$' "$dir/Dockerfile" 2>/dev/null || continue
  if [ ! -f "$CONTRACTS/$service/contract.json" ]; then
    echo "MISSING $service: no contract at contracts/$service"
    failed=1
    continue
  fi
  out="$TMP/$service"
  docker build -q --no-cache-filter gen --target gen-out \
    --build-context contract="$CONTRACTS/$service" -o "type=local,dest=$out" "$dir" >/dev/null
  for fresh in $(cd "$out" && find . -type f | sort); do
    path="services/$service/${fresh#./}"
    committed="$dir/${fresh#./}"
    if [ "$write" = 1 ]; then
      mkdir -p "$(dirname "$committed")"
      cp "$out/$fresh" "$committed"
      echo "wrote   $path"
    elif cmp -s "$out/$fresh" "$committed"; then
      echo "ok      $path"
    elif [ -f "$committed" ]; then
      echo "STALE   $path: differs from what its contract generates ($(diff "$out/$fresh" "$committed" | grep -c '^[<>]') lines); run tools/contracts/check.sh --write"
      failed=1
    else
      echo "MISSING $path: not committed; run tools/contracts/check.sh --write"
      failed=1
    fi
  done
done
exit "$failed"
