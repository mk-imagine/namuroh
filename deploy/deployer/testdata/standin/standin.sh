#!/bin/sh
# A stand-in for each of namuroh's images, for the deployer's test: it logs
# what it's asked to do, with its version, to the shared volume's log.
set -eu
V="$(cat /version)"
case "$1" in
  step)
    # The step /events/fail names fails, as any step can (#260).
    if [ "$(cat /events/fail 2>/dev/null || true)" = "$2" ]; then
      echo "$2 $V: failed" >> /events/log; echo "$2 $V: failed on purpose (test.sh)" >&2; exit 1
    fi
    # The migration runner refuses a schema ahead of its own files, as the
    # real one does (a recorded file missing from disk, ADR 0003).
    if [ "$2" = migrate ]; then
      at="$(cat /events/schema 2>/dev/null || echo "$V")"
      [ "$(printf '%s\n%s\n' "$at" "$V" | sort | tail -1)" = "$V" ] ||
        { echo "migrate $V: the schema is at $at, ahead of these files" >&2; exit 1; }
      echo "$V" > /events/schema
    fi
    # A step given a secret and its version (#169) logs both.
    extra=""
    [ -z "${DUMP_FILE:-}" ] || extra=" dump=$(cat "$DUMP_FILE")@$(cat "$DUMP_VERSION_FILE")"
    echo "$2 $V$extra" >> /events/log ;;
  keycloak-version) cat /events/kc-schema 2>/dev/null || echo none ;;
  # The pre-upgrade backup of Keycloak's schema (#206): it passes, fails, or
  # runs out of time, as /events/backup-mode says (ok by default).
  pre-upgrade-backup)
    at="$(cat /events/kc-schema)"
    case "$(cat /events/backup-mode 2>/dev/null || echo ok)" in
      ok) echo "backup keycloak $at" >> /events/log; echo "backed up: pre-upgrade/keycloak-$at.dmp" ;;
      fail) echo "backup keycloak $at: failed" >> /events/log
        echo "error: the pre-upgrade backup keycloak-$at: failed: a migration or another backup holds the run lock" >&2; exit 1 ;;
      timeout) echo "backup keycloak $at: timed out" >> /events/log
        echo "error: the backup didn't finish in 600 s; its job may still be running" >&2; exit 1 ;;
    esac ;;
  # The migrations the schema has and these files don't, as the real
  # runner's `ahead` lists them.
  ahead)
    at="$(cat /events/schema 2>/dev/null || echo "$V")"
    [ "$(printf '%s\n%s\n' "$at" "$V" | sort | tail -1)" = "$V" ] || echo "svc_test/$at.sql" ;;
  owner) echo "$V" > /events/kc-schema; echo "keycloak-owner $V" >> /events/log ;;
  serve)
    # Keycloak validates its schema, as the real one does: another
    # version's schema stops it.
    if [ "$2" = keycloak ] && [ -f /events/kc-schema ] && [ "$(cat /events/kc-schema)" != "$V" ]; then
      echo "keycloak $V: refused, its schema is at $(cat /events/kc-schema)" >> /events/log; exit 1
    fi
    extra=""
    [ -z "${SECRET_FILE:-}" ] || extra=" secret=$(cat "$SECRET_FILE") setting=${SETTING:-}"
    echo "$2 $V$extra" >> /events/log
    touch /tmp/ready
    exec sleep 2147483647 ;;
  *) echo "standin.sh: $*?" >&2; exit 2 ;;
esac
