#!/bin/bash
# Secrets as files (ADR 0013) for programs that read only environment
# variables: Keycloak, and keycloak-config-cli, whose image copies this.
#   file-env.sh PROGRAM [ARG...]
# For each <NAME>_FILE that points into /run/secrets/, reads that file into
# <NAME>, then runs the program. Only /run/secrets/ counts: Keycloak has
# options of its own ending in _FILE, such as KC_HTTPS_CERTIFICATE_FILE,
# which must reach it untouched. A trailing newline is dropped. Both <NAME>
# and <NAME>_FILE set, or an empty file, stops here.
set -euo pipefail
for var in $(compgen -e); do
  [[ $var == *_FILE && ${!var} == /run/secrets/* ]] || continue
  name="${var%_FILE}"
  if [[ -n ${!name+set} ]]; then
    echo "file-env.sh: both $name and $var are set" >&2
    exit 1
  fi
  value="$(< "${!var}")"
  if [[ -z $value ]]; then
    echo "file-env.sh: $var: ${!var} is empty" >&2
    exit 1
  fi
  export "$name=$value"
  unset "$var"
done
exec "$@"
