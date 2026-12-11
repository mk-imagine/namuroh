#!/bin/sh
# S1's runner, applying S1's and S2's migrations: the two _admin folders as one
# sequence (their numbering is shared), then each service's folder as its
# owner. With KEEP_GOING=1, a failed step doesn't stop the rest.
set -u
mkdir -p /tmp/admin && cp /s1/_admin/*.sql /s2/_admin/*.sql /s5/migrations/_admin/*.sql /tmp/admin/
step() {
  name=$1; shift
  if "$@"; then echo "migrate $name: ok"; else echo "migrate $name: FAILED"; [ "${KEEP_GOING:-0}" = 1 ] || exit 1; fi
}
step _admin python /app/migrate.py /tmp/admin
step svc_go env DB_USER=svc_go DB_PASSWORD="$MIG_SVC_GO_PASSWORD" python /app/migrate.py /s1/svc_go
step svc_keycloak env DB_USER=svc_keycloak DB_PASSWORD="$MIG_SVC_KEYCLOAK_PASSWORD" python /app/migrate.py /s2/svc_keycloak
