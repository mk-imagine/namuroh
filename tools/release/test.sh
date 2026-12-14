#!/bin/sh
# Tests sign.sh and verify.sh with a throwaway registry and throwaway keys.
# cosign runs on an --internal Docker network with no route to the internet,
# so a signature that tried to reach Sigstore's public log would fail. Checks:
#   a release signed with key A, commit X, refs/heads/main verifies;
#   it doesn't verify for another commit, another key, or with no signature;
#   a signature recording another branch doesn't verify;
#   a wrong password, or a tag instead of a digest, can't sign;
#   check-key.sh passes the right key and password for its public key, and
#   refuses a wrong password, a trailing newline, and another key's public key;
#   release records (#92): the first needs every image; a later one keeps the
#   previous digest for each image it didn't release; an unsigned image, one
#   signed for another commit, or a missing one, publishes nothing and leaves main where it was; and
#   last-record.sh finds the last record's commit, or none for a record that
#   doesn't verify.
# Removes everything afterward. Needs only Docker.
set -eu
cd "$(dirname "$0")"
HERE="$(pwd)"
RUN_ID="release-test-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
WORK="$(mktemp -d)"
REGISTRY="registry:3.0.0@sha256:6c5666b861f3505b116bb9aa9b25175e71210414bd010d92035ff64018f9457e"
# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() {
  docker rm -f "$RUN_ID-registry" >/dev/null 2>&1 || true
  docker network rm "$RUN_ID" >/dev/null 2>&1 || true
  docker rmi -f "$RUN_ID-a" "$RUN_ID-b" "$RUN_ID-c" "$RUN_ID-d" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

docker network create --internal "$RUN_ID" >/dev/null
docker run -d --name "$RUN_ID-registry" --network "$RUN_ID" --network-alias registry "$REGISTRY" >/dev/null

# cosign and crane on the registry's network, with no registry credentials
# (not DOCKER_CONFIG, which would also change the docker command's own).
export COSIGN_NETWORK="$RUN_ID" COSIGN_REGISTRY_FLAGS="--allow-http-registry" CRANE_FLAGS="--insecure"
export COSIGN_DOCKER_CONFIG="$WORK/docker"
mkdir -p "$COSIGN_DOCKER_CONFIG" && echo '{}' > "$COSIGN_DOCKER_CONFIG/config.json"
# shellcheck source=tools/release/crane.sh
. "$HERE/crane.sh"

# Four tiny images, pushed into the throwaway registry from inside its network.
for x in a b c d; do
  mkdir -p "$WORK/$x" && echo "$x" > "$WORK/$x/x"
  printf 'FROM scratch\nCOPY x /x\n' > "$WORK/$x/Dockerfile"
  docker build -q -t "$RUN_ID-$x" "$WORK/$x" >/dev/null
  docker save "$RUN_ID-$x" -o "$WORK/$x.tar"
done
# push TAR REPO:TAG prints REPO@DIGEST.
push() { CRANE_WORK="$WORK" crane push "/work/$1.tar" "registry:5000/$2" 2>/dev/null; }
for _ in 1 2 3 4 5; do A="$(push a namuroh-test:a)" && break; sleep 1; done
B="$(push b namuroh-test:b)"
echo "images: $A, $B"

# Two throwaway key pairs, A and B.
mkdir -p "$WORK/keys"
for k in A B; do
  mkdir -p "$WORK/keys/$k"
  docker run --rm --user "$AS_CALLER" -e HOME=/tmp -e COSIGN_PASSWORD="pw-$k" -v "$WORK/keys/$k:/k" -w /k \
    "ghcr.io/sigstore/cosign/cosign:v3.1.6@sha256:7d08ec40d6f6fd9ced81a498c367ee6d4dd90d73218f58a791f78661bdbef769" \
    generate-key-pair >/dev/null 2>&1
done

failures=0
expect() {
  want="$1"; shift
  if "$@" >"$WORK/out" 2>&1; then got=pass; else got=fail; fi
  if [ "$got" = "$want" ]; then echo "PASS ($want): $label"
    if [ "$want" = fail ] && [ -n "${SHOW_REASONS:-}" ]; then grep -v '^WARNING\|^$' "$WORK/out" | tail -1 | cut -c1-160 | sed 's/^/    why: /'; fi
  else
    echo "FAIL (wanted $want, got $got): $label"; sed 's/^/    /' "$WORK/out" | tail -5; failures=$((failures + 1)); fi
}
# shellcheck disable=SC2329 # run through expect
sign() { COSIGN_PRIVATE_KEY="$(cat "$WORK/keys/$1/cosign.key")" COSIGN_PASSWORD="$2" "$HERE/sign.sh" "$3" "$4" "$5"; }

label="sign image a with key A, commit X, main";      expect pass sign A pw-A "$A" X refs/heads/main
label="a verifies with key A";                        expect pass "$HERE/verify.sh" "$WORK/keys/A/cosign.pub" "$A"
label="a verifies with key A for commit X";           expect pass "$HERE/verify.sh" "$WORK/keys/A/cosign.pub" "$A" X
label="a doesn't verify for commit Y";                expect fail "$HERE/verify.sh" "$WORK/keys/A/cosign.pub" "$A" Y
label="a doesn't verify with key B";                  expect fail "$HERE/verify.sh" "$WORK/keys/B/cosign.pub" "$A"
label="b, unsigned, doesn't verify";                  expect fail "$HERE/verify.sh" "$WORK/keys/A/cosign.pub" "$B"
label="sign b with key A, recording another branch";  expect pass sign A pw-A "$B" X refs/heads/feature
label="b, signed from another branch, doesn't verify"; expect fail "$HERE/verify.sh" "$WORK/keys/A/cosign.pub" "$B"
label="a wrong password can't sign";                  expect fail sign A wrong "$B" X refs/heads/main
label="b still doesn't verify";                       expect fail "$HERE/verify.sh" "$WORK/keys/A/cosign.pub" "$B"
label="a tag, not a digest, isn't signed";            expect fail sign A pw-A registry:5000/namuroh-test:a X refs/heads/main
label="a tag, not a digest, isn't verified";          expect fail "$HERE/verify.sh" "$WORK/keys/A/cosign.pub" registry:5000/namuroh-test:a
# shellcheck disable=SC2329 # run through expect
checkkey() { COSIGN_PRIVATE_KEY="$(cat "$WORK/keys/$1/cosign.key")" COSIGN_PASSWORD="$2" "$HERE/check-key.sh" "$WORK/keys/$3/cosign.pub"; }
label="check-key: key A, its password, public key A";   expect pass checkkey A pw-A A
label="check-key: a wrong password";                    expect fail checkkey A wrong A
label="check-key: the password plus a trailing newline"; expect fail checkkey A "pw-A
" A
label="check-key: key A against public key B";          expect fail checkkey A pw-A B

# --- Release records (#92), for two images, a and b ---------------------------
X=1111111111111111111111111111111111111111 Y=2222222222222222222222222222222222222222
Z=3333333333333333333333333333333333333333 W=4444444444444444444444444444444444444444
export RELEASE_IMAGES="$WORK/images.json" RECORD_SOURCE="$WORK/release"
echo '[{"name": "a"}, {"name": "b"}]' > "$RELEASE_IMAGES"
mkdir -p "$RECORD_SOURCE" && printf 'services: {}\n' > "$RECORD_SOURCE/compose.yaml"
AX="$(push a namuroh-a:sha-$X)"; BX="$(push b namuroh-b:sha-$X)"; AY="$(push c namuroh-a:sha-$Y)"; push d "namuroh-b:sha-$Z" >/dev/null; push b "namuroh-b:sha-$W" >/dev/null
sign A pw-A "$AX" "$X" refs/heads/main >/dev/null 2>&1
sign A pw-A "$BX" "$X" refs/heads/main >/dev/null 2>&1
sign A pw-A "$AY" "$Y" refs/heads/main >/dev/null 2>&1
# shellcheck disable=SC2329 # run through expect
record() { RELEASED="$1" COSIGN_PRIVATE_KEY="$(cat "$WORK/keys/A/cosign.key")" COSIGN_PASSWORD=pw-A \
  "$HERE/record.sh" registry:5000 "$WORK/keys/A/cosign.pub" "$2" "$3" refs/heads/main; }
# last KEY prints the lines last-record.sh writes for $GITHUB_OUTPUT.
last() { "$HERE/last-record.sh" registry:5000 "$WORK/keys/$1/cosign.pub" 2>/dev/null; }
# shellcheck disable=SC2329 # run through expect
last_is() { last "$1" | grep -qx "commit=$2"; }
# shellcheck disable=SC2329 # run through expect
main_lists() { # COMMIT A_REF B_REF: the record tagged main, and its compose file
  CRANE_WORK='' crane export registry:5000/namuroh-release:main - > "$WORK/rec.tar" 2>/dev/null &&
  tar -tf "$WORK/rec.tar" | grep -qx compose.yaml &&
  tar -xOf "$WORK/rec.tar" release.json | python3 -I -c 'import json, sys
r = json.load(sys.stdin); want = {"commit": sys.argv[1], "images": {"a": sys.argv[2], "b": sys.argv[3]}}
sys.exit(0 if r == want else f"recorded {r}")' "$1" "$2" "$3"; }

label="record: none yet, so last-record says none";      expect pass last_is A none
label="record: a first record needs every image";        expect fail record '[{"name":"a"}]' none "$X"
label="record: the first, with a and b at X";            expect pass record '[{"name":"a"},{"name":"b"}]' none "$X"
label="record: main lists X's a and b, and compose.yaml"; expect pass main_lists "$X" "$AX" "$BX"
label="record: last-record finds X";                     expect pass last_is A "$X"
PREV="$(last A | sed -n 's/^previous=//p')"
label="record: Y releases only a, keeping X's b";         expect pass record '[{"name":"a"}]' "$PREV" "$Y"
label="record: main lists Y's a and X's b";               expect pass main_lists "$Y" "$AY" "$BX"
PREV="$(last A | sed -n 's/^previous=//p')"
label="record: an unsigned image publishes nothing";      expect fail record '[{"name":"b"}]' "$PREV" "$Z"
label="record: one signed for another commit, nothing";   expect fail record '[{"name":"b"}]' "$PREV" "$W"
label="record: a missing image publishes nothing";        expect fail record '[{"name":"a"}]' "$PREV" "$Z"
label="record: main still lists Y";                       expect pass main_lists "$Y" "$AY" "$BX"
label="record: one that doesn't verify counts as none";   expect pass last_is B none

[ "$failures" -eq 0 ] && echo "ALL PASS" || echo "$failures FAILED"
exit "$failures"
