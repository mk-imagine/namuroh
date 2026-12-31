#!/bin/sh
# The browser test (#34), and #87's "done when": a real browser uses the app
# (ADR 0018), signs in through the gateway, uses whoami and the admin area,
# and signs out; pages are pre-rendered as they're published (ADR 0019). The
# whole local stack runs from empty as its own Compose project. The test runs
# in three parts: before_restart; renderer_down, with the renderer stopped;
# and after_restart, once the renderer is back and the gateway and Redis have
# restarted, when sessions must survive (#33). Between them, this script
# checks the published volume and the renderer's network, and rewrites one
# file as an older release's would be. Afterward, the gateway's log must show
# one refresh for the 20 requests at once (#32), no service's log may hold a
# value from a query, which can be a visitor's other income (ADR 0025), and
# the proxy's holds no line of its own health check. The stack's proxy allows
# the browser's sign-ins more than production's limit (compose.yaml here); the
# limit is checked against a fresh proxy with production's (#213). EXAMPLE_OUT
# names a file for the lottery's live answers, in its worked example's form
# (services/app/README.md). Needs only Docker.
set -eu
cd "$(dirname "$0")"
ROOT="$(cd ../.. && pwd)"
RUN_ID="browser-test-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
ENV_FILE="$(mktemp)"
LOG="$(mktemp)"
# Short access tokens, so the test sees a refresh within a minute.
export KC_GATEWAY_TOKEN_LIFESPAN=45
# A visitor's other income, typed in the browser and sent by the requests at
# the end: no log may hold it.
PRIVATE=8642097
compose() { docker compose --project-directory "$ROOT" -f "$ROOT/compose.yaml" -f "$ROOT/tools/browser/compose.yaml" -p "$RUN_ID" --env-file "$ENV_FILE" "$@"; }
# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() {
  docker rm -f "$RUN_ID-limit" >/dev/null 2>&1 || true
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
compose up -d --wait quakes-feed quakes lottery
compose up -d --wait app proxy
compose --profile deploy run --rm -T proxy-ca >/dev/null
compose up -d --wait redis gateway app-render

browser() {
  docker run --rm --network "${RUN_ID}_default" -v "$RUN_ID-state:/state" \
    -e SITE=https://namuroh.test -e KEYCLOAK=https://auth.namuroh.test \
    -e KEYCLOAK_DIRECT=http://keycloak:8080 -e STATE_DIR=/state \
    -e EXAMPLE=/example.json -v "$ROOT/services/app/src/lottery/example.json:/example.json:ro" -e PRIVATE="$PRIVATE" \
    -e TOKEN_LIFESPAN="$KC_GATEWAY_TOKEN_LIFESPAN" -e KC_LOCAL_TEST_PASSWORD -e KC_BOOTSTRAP_ADMIN_PASSWORD \
    "$RUN_ID" "$@"
}
# The state volume is written by the test's own user.
docker run --rm -v "$RUN_ID-state:/state" --entrypoint chown "$RUN_ID" pwuser /state 2>/dev/null ||
  docker run --rm -u 0 -v "$RUN_ID-state:/state" --entrypoint chown "$RUN_ID" pwuser /state

# The published volume, as the renderer alone writes it, read in its own
# container: published pages' files, and this release's assets.
volume() { compose exec -T app-render sh -c "$1"; }
fail() { echo "FAIL: $*" >&2; status=1; }

status=0
browser -m before_restart || status=$?
if [ -n "${EXAMPLE_OUT:-}" ]; then
  docker run --rm -v "$RUN_ID-state:/state:ro" --entrypoint cat "$RUN_ID" /state/example.json > "$ROOT/$EXAMPLE_OUT"
fi

# After the first part: about's file and this release's script on the
# volume; the browser test's page, unpublished then deleted, has none.
files=$(volume 'ls /published/pages')
echo "published files: $(printf '%s' "$files" | tr '\n' ' ')"
printf '%s\n' "$files" | grep -qx about.html || fail "no file for the published page about"
printf '%s\n' "$files" | grep -q '^browser-test' && fail "the deleted page's file is still on the volume"
script=$(compose exec -T app sh -c 'ls /srv/assets' | grep -m1 '^index-.*\.js$')
volume "test -f /published/assets/$script" || fail "this release's $script isn't kept on the volume"

# Nothing but the pages service reaches the renderer: from the project's
# network, its name doesn't resolve; through the front door, its routes are
# the app's 404s. It reaches nothing but the pages service either. The
# pages service does reach it, or the check above proves nothing.
# shellcheck disable=SC2016 # expanded by the container's shell
reach=$(docker run --rm --network "${RUN_ID}_default" --entrypoint sh "$RUN_ID" -c '
  echo "$(curl -s -m 3 -o /dev/null -w "%{http_code}" -X POST http://app-render:8080/render/about) direct"
  echo "$(curl -sk -o /dev/null -w "%{http_code}" -X POST https://namuroh.test/render/about) front-door"
  echo "$(curl -sk -o /dev/null -w "%{http_code}" -X POST https://namuroh.test/rebuild) front-door"')
printf '%s\n' "$reach" | sed 's/^/renderer from outside: /'
printf '%s\n' "$reach" | grep -q '^000 direct$' || fail "the renderer answers on the project's network"
printf '%s\n' "$reach" | grep -v direct | grep -Eqv '^40[45] ' && fail "the front door reaches the renderer"
compose exec -T pages node -e 'fetch("http://app-render:8080/healthz").then(r => process.exit(r.ok ? 0 : 1), () => process.exit(1))' ||
  fail "the pages service doesn't reach the renderer"
volume 'node -e "fetch(\"http://gateway:8000/healthz\", {signal: AbortSignal.timeout(3000)}).then(() => process.exit(1), () => process.exit(0))"' ||
  fail "the renderer reaches the gateway: its network isn't its own"

# The renderer down: saves still save, and say they weren't rendered.
compose stop app-render >/dev/null
browser -m renderer_down || status=$?
# Back: its start rebuilds every page, repairing what was missed.
compose up -d --wait app-render

# about's file as an older release's: naming a script this release's image
# doesn't have, which only the volume keeps (test_old_releases_page_finds_its_assets).
volume "cp /published/assets/$script /published/assets/index-oldrelease.js &&
  sed -i 's#/assets/$script#/assets/index-oldrelease.js#' /published/pages/about.html &&
  grep -q index-oldrelease.js /published/pages/about.html" || fail "couldn't write an older release's file"

compose restart redis gateway >/dev/null
compose up -d --wait redis gateway
browser -m after_restart || status=$?

# An emptied volume, as after a VM rebuild or a restore: the renderer's
# start writes every published page again.
volume 'rm -f /published/pages/*'
compose restart app-render >/dev/null
compose up -d --wait app-render
# shellcheck disable=SC2016 # expanded by the container's shell
back=$(docker run --rm --network "${RUN_ID}_default" --entrypoint sh "$RUN_ID" -c '
  for p in about published-while-down; do echo "$(curl -sk -o /dev/null -w "%{http_code}" https://namuroh.test/$p) /$p"; done')
printf '%s\n' "$back" | sed 's/^/after an emptied volume: /'
printf '%s\n' "$back" | grep -qx '200 /about' || fail "the renderer's start didn't write about's file again"
printf '%s\n' "$back" | grep -qx '404 /published-while-down' || fail "a deleted page's address answers"

# Rate limits (#36): past 20 a minute, /login gets 429. The stack's proxy
# allows the browser more (compose.yaml here), so the check runs against a
# fresh proxy of its own (#213): the same image and Caddyfile, with no RATE_
# variable, so production's limits, and no counts from earlier clients. It
# sits on the same network with the same upstreams, behind the split between
# the gateway and the app, so rate_limit runs before handle (ADR 0018).
# Fresh, it lets exactly 20 of 25 through.
docker run -d --rm --name "$RUN_ID-limit" --network "${RUN_ID}_default" \
  -e SITE_HOST=namuroh.test -e AUTH_HOST=auth.namuroh.test -e TLS_MODE=local \
  "$(docker inspect -f '{{.Image}}' "$(compose ps -q proxy)")" >/dev/null
# shellcheck disable=SC2016 # expanded by the container's shell
codes=$(docker run --rm --network "${RUN_ID}_default" -e LIMIT="$RUN_ID-limit" --entrypoint sh "$RUN_ID" -c '
  get() { curl -sk --connect-to "namuroh.test:443:$LIMIT:443" -o /dev/null -w "%{http_code}\n" "https://namuroh.test$1"; }
  for i in $(seq 30); do [ "$(get /healthz)" = 200 ] && break; sleep 1; done
  for i in $(seq 25); do get /login; done')
docker rm -f "$RUN_ID-limit" >/dev/null
limited=$(printf '%s\n' "$codes" | grep -c '^429$' || true)
passed=$(printf '%s\n' "$codes" | grep -c '^30[0-9]$' || true)
echo "rate limit: $passed of 25 sign-in requests let through, $limited refused with 429"
if [ "$passed" -ne 20 ] || [ "$limited" -ne 5 ]; then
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

# No log line holds a query's value (ADR 0025): on the lottery's API it can
# be a visitor's other income. Every request below holds one number, in its
# address and its Referer: answered, refused, and failed at each layer that
# logs a failure, the gateway with the lottery down and Caddy with the
# gateway down. The browser typed the same number in the lottery's screen
# (test_lottery.py). Then no service's log may hold it, and each failure must
# have been logged, or this proves nothing.
ask() {
  # shellcheck disable=SC2016 # expanded by the container's shell
  docker run --rm --network "${RUN_ID}_default" -e PRIVATE="$PRIVATE" --entrypoint sh "$RUN_ID" -c '
    for path in "$@"; do
      curl -sk -H "Referer: https://namuroh.test/lottery?income=$PRIVATE" -o /dev/null -w "%{http_code} " "https://namuroh.test$path"
    done' sh "$@"
}
value="/api/lottery/games/powerball/value?jackpot=1000000000&income="
private="$(ask "$value$PRIVATE" "$value-$PRIVATE" "/about?income=$PRIVATE" "/no-such-page?income=$PRIVATE")"
compose stop lottery >/dev/null 2>&1
private="$private$(ask "$value$PRIVATE")"
compose stop gateway >/dev/null 2>&1
private="$private$(ask "$value$PRIVATE")"
# And a request Caddy's admin endpoint refuses, from inside the container, the
# only place that reaches it.
refused=$(compose exec -T proxy wget -qO /dev/null http://127.0.0.1:2019/config/apps/none/none 2>&1 || true)
echo "a private query, answered, refused and failed: $private"
[ "$private" = "200 400 200 404 502 502 " ] || fail "the private requests' answers aren't 200 400 200 404 502 502"
compose logs --no-color > "$LOG" 2>&1
if grep "$PRIVATE" "$LOG" >&2; then fail "a log line holds a query's value"; fi
grep '^lottery-' "$LOG" | grep '"refused"' | grep -q '"where": "income"' || fail "the lottery logged no refusal of the income"
grep '^gateway-' "$LOG" | grep -q "the service didn't answer" || fail "the gateway logged no failed request"
failed=$(grep '^proxy-' "$LOG" | grep -c '"uri":"/api/lottery/games/powerball/value?REDACTED"' || true)
[ "$failed" -eq 1 ] || fail "Caddy logged the one failed request $failed times"
# The proxy's health check asks its admin endpoint every 2 s, and none of it is
# logged, so failures stay in the log for longer. What the endpoint refuses is.
proxy_health=$(docker inspect -f '{{.State.Health.Status}}' "$(compose ps -q proxy)")
[ "$proxy_health" = healthy ] || fail "the proxy is $proxy_health, so its log says nothing about its health check"
checks=$(grep '^proxy-' "$LOG" | grep -c '"uri":"/config/"' || true)
echo "proxy: $checks log lines from its health check"
[ "$checks" -eq 0 ] || fail "the proxy's log holds its own health check"
grep '^proxy-' "$LOG" | grep '"logger":"admin.api"' | grep -q '"level":"error"' ||
  fail "Caddy logged no error for the request its admin endpoint refused ($refused)"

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
