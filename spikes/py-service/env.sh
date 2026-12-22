#!/bin/sh
# Shared by run-conformance.sh and measure.sh: the env file and secrets, the
# migrations tree, and compose(). Sourced, with ROOT, RUN_ID and ENV_FILE set.
# shellcheck shell=sh

# The repository's secrets (tools/stack.sh), then the spike's two passwords
# beside them, as files, the same way.
write_env() {
  "$ROOT/tools/stack.sh" env "$ENV_FILE"
  for name in svc_pyspike_password svc_pyspike_app_password; do
    printf 'Pw1%s' "$(od -An -N10 -tx1 /dev/urandom | tr -d ' \n')" > "$ENV_FILE.d/$name"
    chmod 444 "$ENV_FILE.d/$name"
  done
  # The repository's migrations with the spike's files added; readable by
  # the runner's own user.
  TREE="$(mktemp -d)"
  cp -R "$ROOT/migrations/." "$TREE/"
  cp -R "$ROOT/spikes/py-service/migrations/." "$TREE/"
  chmod -R a+rX "$TREE"
  echo "MIGRATIONS=$TREE" >> "$ENV_FILE"
}

compose() {
  docker compose --project-directory "$ROOT" -f "$ROOT/compose.yaml" -f "$ROOT/spikes/py-service/conformance.yaml" \
    -p "$RUN_ID" --env-file "$ENV_FILE" "$@"
}

# shellcheck disable=SC2329 # run by the EXIT trap
cleanup() {
  compose --profile tools down --volumes --remove-orphans --rmi local >/dev/null 2>&1 || true
  rm -f "$ENV_FILE"
  rm -rf "${ENV_FILE:?}.d" "${TREE:-/nonexistent}"
}
