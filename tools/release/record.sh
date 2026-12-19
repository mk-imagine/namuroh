#!/bin/sh
# Publishes a release record (ADR 0011, #92), after every image's job:
#   tools/release/record.sh REGISTRY PUBLIC_KEY PREVIOUS COMMIT REF
# PREVIOUS is last-record.sh's previous= (or none); RELEASED, in the
# environment, is the changes job's list of images this run released. The
# record is release.json (record.py), production's compose file from
# deploy/release/ (RECORD_SOURCE for tests), and the deployer's own files
# in deployer/ (#233): those deploy/deployer/files.txt lists, packed by
# deployer-files.sh, whose version release.json names (DEPLOYER_SOURCE, a
# checkout's root, for tests; RECORD_DEPLOYER_DIR, a folder taken as it
# is, and RECORD_DEPLOYER_VERSION, for tests of a bad one). It is pushed as
# REGISTRY/namuroh-release:sha-COMMIT, signed (sign.sh, with the signing
# key's secrets), verified, and only then tagged main, which the deployer
# polls.
set -eu
[ $# -eq 5 ] || { echo "usage: tools/release/record.sh REGISTRY PUBLIC_KEY PREVIOUS COMMIT REF" >&2; exit 2; }
HERE="$(cd "$(dirname "$0")" && pwd)"
REGISTRY="$1"; KEY="$2"; PREVIOUS="$3"; COMMIT="$4"; REF="$5"
SOURCE="${RECORD_SOURCE:-$HERE/../../deploy/release}"
DEPLOYER_SOURCE="${DEPLOYER_SOURCE:-$HERE/../..}"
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

mkdir -p "$W/layer/deployer"
if [ -n "${RECORD_DEPLOYER_DIR:-}" ]; then
  cp -R "$RECORD_DEPLOYER_DIR/." "$W/layer/deployer/"
  deployer="$(sha256sum < "$W/layer/deployer/files.sha256" | cut -c1-64)"
else
  deployer="$(sh "$HERE/deployer-files.sh" pack "$DEPLOYER_SOURCE" "$W/layer/deployer")"
fi
deployer="${RECORD_DEPLOYER_VERSION:-$deployer}"
python3 -I "$HERE/record.py" "$prev" "$W/released" "$COMMIT" "$REGISTRY" "$deployer" > "$W/layer/release.json"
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
