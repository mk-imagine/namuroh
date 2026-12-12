# Sourced by test.sh and apply-check.sh: a throwaway Oracle Free on a private
# Docker network. Names are unique to each run, so runs in parallel don't collide.
# After oracle_start, $ENV_FILE holds DB_DSN, ADMIN_USER, ADMIN_PASSWORD and DATA_TS.
ORACLE_IMAGE=gvenzl/oracle-free:23.26.4-slim-faststart@sha256:cebd977833411a42170777d8e9ccf616a028a2bb137ae96498354ab6c7510268
RUN_ID="migrate-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
ENV_FILE="$(mktemp)"

oracle_cleanup() {
  docker rm -f "$RUN_ID-db" >/dev/null 2>&1 || true
  docker network rm "$RUN_ID" >/dev/null 2>&1 || true
  docker rmi -f "$RUN_ID" >/dev/null 2>&1 || true
  rm -f "$ENV_FILE"
}

oracle_start() {
  password="Pw1$(od -An -N10 -tx1 /dev/urandom | tr -d ' \n')"
  printf 'ORACLE_PASSWORD=%s\nADMIN_PASSWORD=%s\nADMIN_USER=system\nDB_DSN=%s-db:1521/FREEPDB1\nDATA_TS=USERS\n' \
    "$password" "$password" "$RUN_ID" > "$ENV_FILE"
  docker network create "$RUN_ID" >/dev/null
  docker run -d --name "$RUN_ID-db" --network "$RUN_ID" --env-file "$ENV_FILE" "$ORACLE_IMAGE" >/dev/null
  i=0
  until docker logs "$RUN_ID-db" 2>&1 | grep -q "DATABASE IS READY TO USE"; do
    i=$((i + 1))
    if [ "$i" -gt 120 ]; then
      echo "Oracle Free didn't start in 10 minutes" >&2
      docker logs --tail 30 "$RUN_ID-db" >&2
      return 1
    fi
    sleep 5
  done
}
