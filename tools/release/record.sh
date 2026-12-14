#!/bin/sh
# Publishes a release record (ADR 0011, #92), after every image's job:
#   tools/release/record.sh REGISTRY PUBLIC_KEY PREVIOUS COMMIT REF
# PREVIOUS is last-record.sh's previous= (or none); RELEASED, in the
# environment, is the changes job's list of images this run released. The
# record is release.json (record.py), plus production's compose file from
# deploy/release/ (RECORD_SOURCE for tests). It is pushed as
# REGISTRY/namuroh-release:sha-COMMIT, signed (sign.sh, with the signing
# key's secrets), verified, and only then tagged main, which the deployer
# polls.
set -eu
[ $# -eq 5 ] || { echo "usage: tools/release/record.sh REGISTRY PUBLIC_KEY PREVIOUS COMMIT REF" >&2; exit 2; }
HERE="$(cd "$(dirname "$0")" && pwd)"
REGISTRY="$1"; KEY="$2"; PREVIOUS="$3"; COMMIT="$4"; REF="$5"
SOURCE="${RECORD_SOURCE:-$HERE/../../deploy/release}"
: "${RELEASED:?the images this run released, as JSON}"
CRANE_WORK="$(mktemp -d)"
# shellcheck disable=SC2064 # expand now: the folder to remove is this one
trap "rm -rf '$CRANE_WORK'" EXIT
export CRANE_WORK
# shellcheck source=tools/release/crane.sh
. "$HERE/crane.sh"
W="$CRANE_WORK"

prev=none
if [ "$PREVIOUS" != none ]; then
  crane export "$PREVIOUS" - | tar -xOf - release.json > "$W/previous.json"
  prev="$W/previous.json"
fi

# This run's images, by their sha-COMMIT tags, each verified for this commit.
: > "$W/released"
for name in $(printf '%s' "$RELEASED" | python3 -I -c 'import json, sys; print(" ".join(i["name"] for i in json.load(sys.stdin)))'); do
  digest="$(crane digest "$REGISTRY/namuroh-$name:sha-$COMMIT")"
  "$HERE/verify.sh" "$KEY" "$REGISTRY/namuroh-$name@$digest" "$COMMIT" >/dev/null
  echo "$name $REGISTRY/namuroh-$name@$digest" >> "$W/released"
done

mkdir "$W/layer"
python3 -I "$HERE/record.py" "$prev" "$W/released" "$COMMIT" "$REGISTRY" > "$W/layer/release.json"
if [ -d "$SOURCE" ]; then
  find "$SOURCE" -maxdepth 1 -type f ! -name release.json -exec cp {} "$W/layer/" \;
fi
(cd "$W/layer" && tar -cf ../layer.tar --owner=0 --group=0 --numeric-owner -- *)

crane append -f /work/layer.tar -t "$REGISTRY/namuroh-release:sha-$COMMIT" >/dev/null
digest="$(crane digest "$REGISTRY/namuroh-release:sha-$COMMIT")"
record="$REGISTRY/namuroh-release@$digest"
"$HERE/sign.sh" "$record" "$COMMIT" "$REF"
"$HERE/verify.sh" "$KEY" "$record" "$COMMIT"
crane tag "$record" main >/dev/null
echo "record: $record"
sed 's/^/  /' "$W/layer/release.json"
