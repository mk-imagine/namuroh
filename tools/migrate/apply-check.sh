#!/bin/sh
# Apply the repository's migrations as CI does: the local stack's `db` and
# `migrate` (compose.yaml), from empty, as a Compose project of its own.
# Everything is applied counting DDL (#14), then the runner runs once more and
# must find nothing to apply, and no page may be published. A schema's
# password reaches the runner only if compose.yaml wires it, so this also
# checks that wiring. Last, the services' session caps, as applied, must fit
# ADR 0010's budget (#61), and the keep-alive's user must sign in (#90). Then
# the nightly backup's checks, and a restore into a fresh database (ADR 0009).
# MIGRATIONS (an absolute path) tries another tree. Needs only Docker.
set -eu
cd "$(dirname "$0")"
ROOT="$(cd ../.. && pwd)"
RUN_ID="migrate-apply-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
ENV_FILE="$(mktemp)"
compose() { docker compose --project-directory "$ROOT" -f "$ROOT/compose.yaml" -p "$RUN_ID" --env-file "$ENV_FILE" "$@"; }
cleanup() {
  compose down --volumes --remove-orphans --rmi local >/dev/null 2>&1 || true
  rm -f "$ENV_FILE"
  rm -rf "${ENV_FILE:?}.d"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

../stack.sh env "$ENV_FILE"
compose build -q migrate
compose up -d --quiet-pull --wait db
compose run --rm -T migrate
again="$(compose run --rm -T migrate apply /migrations)"
echo "$again"
[ "$again" = "nothing to apply" ] || { echo "a second run applied something" >&2; exit 1; }
# Production's migrations publish no page: nothing is public until a page is
# real and pre-rendered (Stage 2's third slice). The local stack and the tests
# publish theirs with tools/fixtures/, which this never runs.
compose run --rm -T --entrypoint python migrate -I - <<'PY'
import os, oracledb
with oracledb.connect(user=os.environ["ADMIN_USER"], dsn=os.environ["DB_DSN"],
                      password=open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip()) as c:
    pages = [r[0] for r in c.cursor().execute("select slug from svc_pages.pages where published order by 1")]
    drafts = c.cursor().execute("select count(*) from svc_pages.pages where not published").fetchone()[0]
if pages or not drafts:
    raise SystemExit(f"FAIL production's migrations publish pages {pages}, or seed no draft ({drafts})")
print(f"PASS production's migrations publish no page: {drafts} draft(s), none published")
PY
compose run --rm -T --entrypoint python migrate /app/session_budget.py
# The keep-alive (ADR 0001, #90): its user, as the admin folder made it,
# signs in and runs its query, as production's VM does each day.
compose run --rm -T -v "$ROOT/deploy/deployer/keepalive.py:/keepalive.py:ro" --entrypoint python migrate \
  -I /keepalive.py < "$ENV_FILE.d/keepalive_password"
# The nightly backup's job, its lock and its retries (ADR 0009, #94).
compose run --rm -T -v "$PWD/backup_check.py:/backup_check.py:ro" --entrypoint python migrate /backup_check.py
# Last, as it remakes the database: a restore into a fresh one, admin folder
# first, then a clean migration run (ADR 0009, #52).
compose run --rm -T -v "$PWD/restore_check.py:/restore_check.py:ro" --entrypoint python migrate /restore_check.py
