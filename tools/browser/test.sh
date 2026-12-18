#!/bin/sh
# The browser test (#34), and #87's "done when": a real browser uses the app
# (ADR 0018), signs in through the gateway, uses whoami and the admin area,
# and signs out. The whole local stack runs
# from empty as its own Compose project. Between the test's two parts, the
# gateway and Redis restart, and sessions must survive (#33). Afterward, the
# gateway's log must show one refresh for the 20 requests at once (#32).
# Needs only Docker.
set -eu
cd "$(dirname "$0")"
ROOT="$(cd ../.. && pwd)"
RUN_ID="browser-test-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
ENV_FILE="$(mktemp)"
LOG="$(mktemp)"
# Short access tokens, so the test sees a refresh within a minute.
export KC_GATEWAY_TOKEN_LIFESPAN=45
compose() { docker compose --project-directory "$ROOT" -f "$ROOT/compose.yaml" -p "$RUN_ID" --env-file "$ENV_FILE" "$@"; }
# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() {
  compose --profile deploy down --volumes --remove-orphans --rmi local >/dev/null 2>&1 || true
  docker volume rm -f "$RUN_ID-state" >/dev/null 2>&1 || true
  docker rmi -f "$RUN_ID" >/dev/null 2>&1 || true
  rm -f "$ENV_FILE" "$LOG"
  rm -rf "${ENV_FILE:?}.d"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

../stack.sh env "$ENV_FILE"
set -a
# shellcheck source=/dev/null # a temporary file tools/stack.sh writes
. "$ENV_FILE"
set +a
docker build -q -t "$RUN_ID" . >/dev/null
compose --profile deploy build -q
compose up -d --quiet-pull --wait db
compose run --rm -T migrate >/dev/null
compose run --rm -T fixtures >/dev/null
compose --profile deploy run --rm -T keycloak-owner >/dev/null 2>&1
compose up -d --wait keycloak
compose --profile deploy run --rm -T keycloak-config >/dev/null 2>&1
compose up -d whoami pages
compose up -d --wait app proxy
compose --profile deploy run --rm -T proxy-ca >/dev/null
compose up -d --wait redis gateway

browser() {
  docker run --rm --network "${RUN_ID}_default" -v "$RUN_ID-state:/state" \
    -e SITE=https://namuroh.test -e KEYCLOAK=https://auth.namuroh.test \
    -e KEYCLOAK_DIRECT=http://keycloak:8080 -e STATE_DIR=/state \
    -e TOKEN_LIFESPAN="$KC_GATEWAY_TOKEN_LIFESPAN" -e KC_LOCAL_TEST_PASSWORD -e KC_BOOTSTRAP_ADMIN_PASSWORD \
    "$RUN_ID" "$@"
}
# The state volume is written by the test's own user.
docker run --rm -v "$RUN_ID-state:/state" --entrypoint chown "$RUN_ID" pwuser /state 2>/dev/null ||
  docker run --rm -u 0 -v "$RUN_ID-state:/state" --entrypoint chown "$RUN_ID" pwuser /state

status=0
browser -m before_restart || status=$?
compose restart redis gateway >/dev/null
compose up -d --wait redis gateway
browser -m after_restart || status=$?

# Rate limits (#36), from a client of their own, so the browser's sign-ins
# aren't counted: past 20 a minute, /login gets 429. Behind the split
# between the gateway and the app, so rate_limit runs before handle
# (ADR 0018). First, a minute for the
# browser's sign-ins to leave the window, since a new container may reuse an
# address the browser had: then some must be let through, not only refused.
sleep 61
codes=$(docker run --rm --network "${RUN_ID}_default" --entrypoint sh "$RUN_ID" -c \
  'for i in $(seq 25); do curl -sk -o /dev/null -w "%{http_code}\n" https://namuroh.test/login; done')
limited=$(printf '%s\n' "$codes" | grep -c '^429$' || true)
passed=$(( 25 - limited ))
echo "rate limit: $passed of 25 sign-in requests let through, $limited refused with 429"
if [ "$limited" -lt 1 ] || [ "$passed" -gt 20 ] || [ "$passed" -lt 1 ]; then
  echo "FAIL: /login isn't limited to 20 a minute per address (#36)" >&2
  status=1
fi

# Only the namuroh realm reaches the web (#141): Keycloak's admin console,
# its admin API and the master realm answer 404 at Caddy; the realm's own
# endpoints answer.
# shellcheck disable=SC2016 # expanded by the container's shell
exposure=$(docker run --rm --network "${RUN_ID}_default" --entrypoint sh "$RUN_ID" -c '
  k=https://auth.namuroh.test
  code() { curl -sk -o /dev/null -w "%{http_code}" "$@"; }
  echo "$(code "$k/admin/") GET /admin/"
  echo "$(code "$k/admin/master/console/") GET /admin/master/console/"
  echo "$(code "$k/realms/master/.well-known/openid-configuration") GET /realms/master/.well-known/openid-configuration"
  echo "$(code -X POST -d grant_type=password -d client_id=admin-cli "$k/realms/master/protocol/openid-connect/token") POST /realms/master/protocol/openid-connect/token"
  echo "$(code "$k/admin/realms/namuroh/users") GET /admin/realms/namuroh/users"
  echo "$(code --path-as-is "$k/realms/namuroh/../master/.well-known/openid-configuration") GET /realms/namuroh/../master/.well-known/openid-configuration"
  echo "$(code --path-as-is "$k/realms/namuroh/%2e%2e/master/.well-known/openid-configuration") GET /realms/namuroh/%2e%2e/master/.well-known/openid-configuration"
  echo "$(code --path-as-is "$k/resources/../admin/master/console/") GET /resources/../admin/master/console/"
  echo "$(code "$k/realms/namuroh/.well-known/openid-configuration") GET /realms/namuroh/.well-known/openid-configuration"')
printf '%s\n' "$exposure" | sed 's/^/keycloak exposure: /'
if printf '%s\n' "$exposure" | grep -v '/realms/namuroh/.well-known' | grep -qv '^404 '; then
  echo "FAIL: Caddy passes something outside the namuroh realm to Keycloak (#141)" >&2
  status=1
fi
if ! printf '%s\n' "$exposure" | grep -q '^200 GET /realms/namuroh/.well-known'; then
  echo "FAIL: the namuroh realm's discovery document doesn't answer 200 through Caddy" >&2
  status=1
fi
# A page is public, nothing else of the pages service (Stage 2): dot
# segments sent as is, plain or encoded, never reach the secured list
# (/all) through the public route (/published/*). The browser resolves them before sending.
# shellcheck disable=SC2016 # expanded by the container's shell
escapes=$(docker run --rm --network "${RUN_ID}_default" --entrypoint sh "$RUN_ID" -c '
  s=https://namuroh.test/api/pages
  for p in /published/../all /published/%2e%2e/all /published/about/../../all /published/%2E%2E/all /published/%252e%252e/all; do
    echo "$(curl -sk --path-as-is -o /dev/null -w "%{http_code}" "$s$p") GET /api/pages$p"
  done')
printf '%s\n' "$escapes" | sed 's/^/pages escape: /'
if printf '%s\n' "$escapes" | grep -qv '^401 '; then
  echo "FAIL: a dot segment takes a signed-out request past the public page route" >&2
  status=1
fi
# The raw path reaches the service (#217): an encoded `/` stays inside its
# segment, through Caddy and the gateway, so the pages service sees one slug
# and refuses it (400). Decoded, it would be two segments, or `/all`, and 401.
# shellcheck disable=SC2016 # expanded by the container's shell
encoded=$(docker run --rm --network "${RUN_ID}_default" --entrypoint sh "$RUN_ID" -c '
  s=https://namuroh.test/api/pages
  for p in /published/a%2Fb /published/%2e%2e%2Fall; do
    echo "$(curl -sk --path-as-is -o /dev/null -w "%{http_code}" "$s$p") GET /api/pages$p"
  done')
printf '%s\n' "$encoded" | sed 's/^/pages raw path: /'
if printf '%s\n' "$encoded" | grep -qv '^400 '; then
  echo "FAIL: an encoded / doesn't reach the pages service as sent (#217)" >&2
  status=1
fi
# Caddy answers robots.txt itself, as Keycloak has none: no crawling.
robots=$(docker run --rm --network "${RUN_ID}_default" --entrypoint curl "$RUN_ID" -sk \
  -w '\n%{http_code}' https://auth.namuroh.test/robots.txt)
printf 'robots.txt: %s\n' "$(printf '%s' "$robots" | tr '\n' ' ')"
if [ "$(printf '%s\n' "$robots" | tail -n 1)" != 200 ] || ! printf '%s\n' "$robots" | grep -qx 'Disallow: /'; then
  echo "FAIL: auth.namuroh.test/robots.txt doesn't disallow everything" >&2
  status=1
fi

compose logs --no-color gateway > "$LOG"
refreshes=$(grep -c '"refreshed a session"' "$LOG" || true)
echo "gateway: $refreshes refreshes"
if [ "$refreshes" -lt 1 ]; then
  echo "FAIL: no refresh happened, so the concurrent-refresh test proved nothing" >&2
  status=1
fi
if grep -q 'refresh refused' "$LOG"; then
  echo "FAIL: a refresh was refused, so a session ended (#32)" >&2
  status=1
fi
if [ -n "${KEEP_LOG:-}" ]; then cp "$LOG" "$KEEP_LOG"; fi
exit "$status"
