#!/bin/sh
# A stand-in for each of namuroh's images, for the deployer's test: it logs
# what it's asked to do, with its version, to the shared volume's log.
set -eu
V="$(cat /version)"
case "$1" in
  step) echo "$2 $V" >> /events/log ;;
  keycloak-version) cat /events/kc-schema 2>/dev/null || echo none ;;
  owner) echo "$V" > /events/kc-schema; echo "keycloak-owner $V" >> /events/log ;;
  serve)
    extra=""
    [ -z "${SECRET_FILE:-}" ] || extra=" secret=$(cat "$SECRET_FILE") setting=${SETTING:-}"
    echo "$2 $V$extra" >> /events/log
    touch /tmp/ready
    exec sleep 2147483647 ;;
  *) echo "standin.sh: $*?" >&2; exit 2 ;;
esac
