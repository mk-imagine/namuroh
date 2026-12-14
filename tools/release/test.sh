#!/bin/sh
# Tests sign.sh and verify.sh with a throwaway registry and throwaway keys.
# cosign runs on an --internal Docker network with no route to the internet,
# so a signature that tried to reach Sigstore's public log would fail. Checks:
#   a release signed with key A, commit X, refs/heads/main verifies;
#   it doesn't verify for another commit, another key, or with no signature;
#   a signature recording another branch doesn't verify;
#   a wrong password, or a tag instead of a digest, can't sign;
#   check-key.sh passes the right key and password for its public key, and
#   refuses a wrong password, a trailing newline, and another key's public key.
# Removes everything afterward. Needs only Docker.
set -eu
cd "$(dirname "$0")"
HERE="$(pwd)"
RUN_ID="release-test-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
WORK="$(mktemp -d)"
CRANE="gcr.io/go-containerregistry/crane:v0.22.1@sha256:1f968817b95790bed063f71175aa6b8ff879fa17064020415f3e18bb6e6a36e1"
REGISTRY="registry:3.0.0@sha256:6c5666b861f3505b116bb9aa9b25175e71210414bd010d92035ff64018f9457e"
# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() {
  docker rm -f "$RUN_ID-registry" >/dev/null 2>&1 || true
  docker network rm "$RUN_ID" >/dev/null 2>&1 || true
  docker rmi -f "$RUN_ID-a" "$RUN_ID-b" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

docker network create --internal "$RUN_ID" >/dev/null
docker run -d --name "$RUN_ID-registry" --network "$RUN_ID" --network-alias registry "$REGISTRY" >/dev/null

HERE_DIR="$HERE"
# shellcheck source=tools/release/cosign.sh
. "$HERE_DIR/cosign.sh"   # for AS_CALLER

# Two tiny images, pushed into the throwaway registry from inside its network.
for x in a b; do
  mkdir -p "$WORK/$x" && echo "$x" > "$WORK/$x/x"
  printf 'FROM scratch\nCOPY x /x\n' > "$WORK/$x/Dockerfile"
  docker build -q -t "$RUN_ID-$x" "$WORK/$x" >/dev/null
  docker save "$RUN_ID-$x" -o "$WORK/$x.tar"
done
push() {
  docker run --rm --user "$AS_CALLER" --network "$RUN_ID" -v "$WORK:/w:ro" "$CRANE" push --insecure "/w/$1.tar" "registry:5000/namuroh-test:$1" 2>/dev/null
}
for _ in 1 2 3 4 5; do A="$(push a)" && break; sleep 1; done
B="$(push b)"
echo "images: $A, $B"

# Two throwaway key pairs, A and B.
mkdir -p "$WORK/keys"
# cosign's registry credentials: none, for the throwaway registry. Not
# DOCKER_CONFIG, which would also change the docker command's own config.
export COSIGN_DOCKER_CONFIG="$WORK/docker"
mkdir -p "$COSIGN_DOCKER_CONFIG" && echo '{}' > "$COSIGN_DOCKER_CONFIG/config.json"
for k in A B; do
  mkdir -p "$WORK/keys/$k"
  docker run --rm --user "$AS_CALLER" -e HOME=/tmp -e COSIGN_PASSWORD="pw-$k" -v "$WORK/keys/$k:/k" -w /k \
    "ghcr.io/sigstore/cosign/cosign:v3.1.6@sha256:7d08ec40d6f6fd9ced81a498c367ee6d4dd90d73218f58a791f78661bdbef769" \
    generate-key-pair >/dev/null 2>&1
done
export COSIGN_NETWORK="$RUN_ID" COSIGN_REGISTRY_FLAGS="--allow-http-registry"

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

[ "$failures" -eq 0 ] && echo "ALL PASS" || echo "$failures FAILED"
exit "$failures"
