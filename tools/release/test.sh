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
#   doesn't verify;
#   the deployer's own files (#233): every record carries them in deployer/,
#   exactly as deploy/deployer/files.txt lists them, each matching
#   files.sha256, whose version release.json names; a list naming a key,
#   the deployer's own unit or launch.sh, a path outside the deployer's
#   folders, or leaving out deployer.sh publishes nothing; and
#   deployer-files.sh check refuses an altered file, a file it doesn't list,
#   and a missing one.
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

# The registry on a network of its own, so its ports, 5000 and the debug
# server's 5001, are its own too: runs at the same time don't share them.
docker network create --internal "$RUN_ID" >/dev/null
docker run -d --name "$RUN_ID-registry" --network "$RUN_ID" --network-alias registry "$REGISTRY" >/dev/null

# cosign and crane on the registry's network, with no registry credentials
# (not DOCKER_CONFIG, which would also change the docker command's own).
export COSIGN_NETWORK="$RUN_ID" COSIGN_REGISTRY_FLAGS="--allow-http-registry" CRANE_FLAGS="--insecure"
export COSIGN_DOCKER_CONFIG="$WORK/docker"
mkdir -p "$COSIGN_DOCKER_CONFIG" && echo '{}' > "$COSIGN_DOCKER_CONFIG/config.json"
# shellcheck source=tools/release/crane.sh
. "$HERE/crane.sh"
# Up before any test, or the test ends here saying why (#254): a registry
# that couldn't start would otherwise fail a later step with no word.
registry_up() {
  for _ in $(seq 30); do
    crane catalog registry:5000 >/dev/null 2>&1 && return 0
    [ "$(docker inspect -f '{{.State.Running}}' "$RUN_ID-registry" 2>/dev/null)" = true ] || return 1
    sleep 1
  done
  return 1
}
registry_up || {
  echo "FAIL: the stand-in registry, $RUN_ID-registry, doesn't answer at registry:5000, so no test ran. Its log ends:"
  docker logs --tail 10 "$RUN_ID-registry" 2>&1 | sed 's/^/    /'
  exit 1
} >&2

# Four tiny images, pushed into the throwaway registry from inside its network.
for x in a b c d; do
  mkdir -p "$WORK/$x" && echo "$x" > "$WORK/$x/x"
  printf 'FROM scratch\nCOPY x /x\n' > "$WORK/$x/Dockerfile"
  docker build -q -t "$RUN_ID-$x" "$WORK/$x" >/dev/null
  docker save "$RUN_ID-$x" -o "$WORK/$x.tar"
done
# push TAR REPO:TAG prints REPO@DIGEST.
push() { CRANE_WORK="$WORK" crane push "/work/$1.tar" "registry:5000/$2" 2>/dev/null; }
A="$(push a namuroh-test:a)"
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
# The deployer's files as this checkout's files.txt lists them (#233), and
# their version.
mkdir "$WORK/deployer-files"
DEPLOYER="$("$HERE/deployer-files.sh" pack "$HERE/../.." "$WORK/deployer-files")"
# shellcheck disable=SC2329 # run through expect
main_lists() { # COMMIT A_REF B_REF: the record tagged main, its compose file, and the deployer's files
  CRANE_WORK='' crane export registry:5000/namuroh-release:main - > "$WORK/rec.tar" 2>/dev/null &&
  tar -tf "$WORK/rec.tar" | grep -qx compose.yaml &&
  rm -rf "$WORK/rec" && mkdir "$WORK/rec" && tar -xf "$WORK/rec.tar" -C "$WORK/rec" &&
  [ "$("$HERE/deployer-files.sh" check "$WORK/rec/deployer")" = "$DEPLOYER" ] &&
  diff -r "$WORK/deployer-files" "$WORK/rec/deployer" &&
  python3 -I -c 'import json, sys
r = json.load(open(sys.argv[1]))
want = {"commit": sys.argv[2], "deployer": {"version": sys.argv[5]}, "images": {"a": sys.argv[3], "b": sys.argv[4]}}
sys.exit(0 if r == want else f"recorded {r}")' "$WORK/rec/release.json" "$1" "$2" "$3" "$DEPLOYER"; }
# A checkout whose files.txt is changed by FILTER (a sed script), for records.
# shellcheck disable=SC2329 # run through expect
source_with() {
  rm -rf "$WORK/src" && mkdir -p "$WORK/src/deploy/deployer" && cp -R "$WORK/deployer-files/." "$WORK/src/" &&
  cp "$HERE/../../deploy/deployer/files.txt" "$WORK/src/deploy/deployer/" &&
  sed -i "$1" "$WORK/src/deploy/deployer/files.txt" && cp "$HERE/../../deploy/cosign.pub" "$WORK/src/deploy/" &&
  cp "$HERE/../../deploy/deployer/launch.sh" "$HERE/../../deploy/deployer/namuroh-deployer.service" "$WORK/src/deploy/deployer/"
}
# shellcheck disable=SC2329 # run through expect
record_from() { DEPLOYER_SOURCE="$WORK/src" record "$@"; }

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

# --- The deployer's own files (#233) ------------------------------------------
# Y's a again, which verifies, so each refusal below is the list's.
PREV="$(last A | sed -n 's/^previous=//p')"
source_with 's/^x//'
label="record: the list as it is, from a copy: publishes"; expect pass record_from '[{"name":"a"}]' "$PREV" "$Y"
for bad in "deploy/cosign.pub" "deploy/deployer/namuroh-deployer.service" "deploy/deployer/launch.sh" \
  "deploy/deployer/../../deploy/cosign.pub" "deploy/deployer/testdata/images.json" "deploy/release/compose.yaml"; do
  source_with "\$a 644 $bad"
  label="record: a list naming $bad publishes nothing"; expect fail record_from '[{"name":"a"}]' "$PREV" "$Y"
done
source_with '/ deploy\/deployer\/deployer.sh$/d'
label="record: a list leaving out deployer.sh publishes nothing"; expect fail record_from '[{"name":"a"}]' "$PREV" "$Y"
label="record: main still lists Y, and the deployer's files"; expect pass main_lists "$Y" "$AY" "$BX"
# check, on a copy of the files a record carries.
cp -R "$WORK/deployer-files" "$WORK/df"
label="deployer-files: check passes the files as packed"; expect pass "$HERE/deployer-files.sh" check "$WORK/df"
echo "# altered" >> "$WORK/df/deploy/deployer/drill.sh"
label="deployer-files: an altered file is refused";       expect fail "$HERE/deployer-files.sh" check "$WORK/df"
rm -rf "$WORK/df" && cp -R "$WORK/deployer-files" "$WORK/df" && echo x > "$WORK/df/deploy/deployer/extra.sh"
label="deployer-files: a file it doesn't list is refused"; expect fail "$HERE/deployer-files.sh" check "$WORK/df"
rm -rf "$WORK/df" && cp -R "$WORK/deployer-files" "$WORK/df" && rm "$WORK/df/tools/release/verify.sh"
label="deployer-files: a missing file is refused";         expect fail "$HERE/deployer-files.sh" check "$WORK/df"

[ "$failures" -eq 0 ] && echo "ALL PASS" || echo "$failures FAILED"
exit "$failures"
