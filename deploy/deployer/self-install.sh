#!/bin/sh
# The deployer's own files, installed from the release record (#233). Run by
# deployer.sh, the version running now, never by the version it installs:
#
#   self-install.sh install DIR VERSION
#       DIR is a verified record's deployer/ folder, and VERSION the one its
#       release.json names. Checks the files (deployer-files.sh check), and
#       refuses the version a fallback rolled back (STATE_DIR/self/bad).
#       Stages them in VERSIONS_DIR, where each must pass a syntax check,
#       and the new deployer.sh its own self-test; only then points
#       INSTALL_LINK at them, by one rename, keeping the version before for
#       a fallback (launch.sh). Then makes the units match, below. The run
#       that installs keeps running its own files: it found them through
#       their real path, not the link. The next run uses the new ones.
#   self-install.sh units [ROOT]
#       makes UNIT_DIR's release units (the drill's, the backups' check's,
#       the keep-alive's: every *.service and *.timer the version holds)
#       match ROOT's, by default INSTALL_LINK's: each written by rename,
#       then daemon-reload; a new timer is enabled and started. A unit the
#       release dropped is named, to remove by hand.
#
# Settings, from deployer.sh's environment (deploy/README.md): INSTALL_LINK,
# VERSIONS_DIR, STATE_DIR, PUBLIC_KEY and DEPLOYER_ENV; UNIT_DIR
# (/etc/systemd/system) and SYSTEMCTL (systemctl) for tests.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd -P)"
FILES="$HERE/../../tools/release/deployer-files.sh"
: "${INSTALL_LINK:?}" "${VERSIONS_DIR:?}" "${STATE_DIR:?}" "${PUBLIC_KEY:?}"
UNIT_DIR="${UNIT_DIR:-/etc/systemd/system}"
SYSTEMCTL="${SYSTEMCTL:-systemctl}"
SELF="$STATE_DIR/self"
say() { echo "deployer: $*"; }
die() { echo "deployer: $*" >&2; exit 1; }

# put SRC DEST: DEST becomes SRC's copy, by rename, if it differs.
put() {
  cmp -s "$1" "$2" && return 1
  tmp="$(mktemp "$2.XXXXXX")"
  cat "$1" > "$tmp"
  chmod 644 "$tmp"
  mv -f "$tmp" "$2"
}

# The release's units in a version: every .service and .timer it holds.
units_of() { find "$1/deploy/deployer" -maxdepth 1 -type f \( -name '*.service' -o -name '*.timer' \) | sort; }

units() { # ROOT [ROOT_BEFORE]
  changed="" new=""
  for f in $(units_of "$1"); do
    name="${f##*/}"
    [ -e "$UNIT_DIR/$name" ] || new="$new $name"
    if put "$f" "$UNIT_DIR/$name"; then changed="$changed $name"; fi
  done
  [ -z "$changed" ] || { "$SYSTEMCTL" daemon-reload; say "units written:$changed; systemd reloaded"; }
  for name in $new; do
    case "$name" in *.timer) "$SYSTEMCTL" enable --now "$name"; say "new timer $name enabled and started" ;; esac
  done
  if [ -n "${2:-}" ] && [ -d "$2" ]; then
    for f in $(units_of "$2"); do
      [ -f "$1/deploy/deployer/${f##*/}" ] ||
        say "unit ${f##*/} is no longer in the release: disable and remove it by hand (deploy/README.md)"
    done
  fi
}

# Each script by its own shell, each Python file parsed.
syntax() { # ROOT
  while read -r _ _ path; do
    f="$1/$path"
    case "$path" in
      *.py) python3 -I -c 'import ast, sys; ast.parse(open(sys.argv[1]).read(), sys.argv[1])' "$f" ||
              die "$path doesn't parse" ;;
      *.sh)
        case "$(head -1 "$f")" in
          '#!/bin/bash'*) bash -n "$f" || die "$path doesn't parse" ;;
          '#!/bin/sh'*) sh -n "$f" || die "$path doesn't parse" ;;
          *) die "$path names no shell (#!/bin/sh or #!/bin/bash)" ;;
        esac ;;
    esac
  done < "$1/files.sha256"
}

# Versions other than the running one and the one before it go, unless a
# drill or a keep-alive is running, perhaps from one of them.
prune() { # KEEP...
  flock -n "$STATE_DIR/drill.lock" true 2>/dev/null && flock -n "$STATE_DIR/keepalive.lock" true 2>/dev/null || return 0
  for d in "$VERSIONS_DIR"/*; do
    [ -d "$d" ] || continue
    case " $* " in *" ${d##*/} "*) continue ;; esac
    rm -rf "${d:?}"
  done
}

install_version() { # DIR VERSION
  dir="$1" want="$2"
  version="$(sh "$FILES" check "$dir")" || die "the record's deployer files don't check out: not installed"
  [ "$version" = "$want" ] || die "release.json names deployer version $want, but its files are $version: not installed"
  # The trust root is never among them: the key that verifies releases
  # stays where only send-deployer.sh writes it.
  key="$(readlink -f "$PUBLIC_KEY")"
  case "$key" in "$(readlink -f "$VERSIONS_DIR")"/*|"$(readlink -f "$INSTALL_LINK")"/*)
    die "PUBLIC_KEY ($PUBLIC_KEY) is inside the files a release installs: it must stay out of them" ;;
  esac
  current="$(readlink -f "$INSTALL_LINK")"
  current="${current##*/}"
  if [ "$version" = "$current" ]; then say "the deployer's files are the record's, version $version"; return 0; fi
  if grep -qxF "$version" "$SELF/bad" 2>/dev/null; then
    die "not installing the deployer's files, version $version: a fallback rolled it back (launch.sh). To try it again, remove it from $SELF/bad"
  fi
  mkdir -p "$SELF"

  # Staged whole first, so a failure here leaves nothing half-installed.
  stage="$(mktemp -d "$VERSIONS_DIR/.new.XXXXXX")"
  trap 'rm -rf "$stage"' EXIT
  while read -r mode _ path; do
    mkdir -p "$stage/${path%/*}"
    cp "$dir/$path" "$stage/$path"
    chmod "$mode" "$stage/$path"
  done < "$dir/files.sha256"
  cp "$dir/files.sha256" "$stage/files.sha256"
  chmod 644 "$stage/files.sha256"
  [ "$(sh "$FILES" check "$stage")" = "$version" ] || die "the staged copy doesn't check out: not installed"
  syntax "$stage"
  log="$(mktemp)"
  if ! DEPLOYER_ENV="${DEPLOYER_ENV:-/etc/namuroh/deployer.env}" "$stage/deploy/deployer/deployer.sh" self-test > "$log" 2>&1; then
    why="$(tail -1 "$log")"; rm -f "$log"
    die "the new deployer's self-test failed, so it isn't installed: $why"
  fi
  rm -f "$log"
  chmod 755 "$stage"
  if [ -d "$VERSIONS_DIR/$version" ] && [ "$(sh "$FILES" check "$VERSIONS_DIR/$version" 2>/dev/null)" = "$version" ]; then
    rm -rf "$stage"
  else
    rm -rf "${VERSIONS_DIR:?}/$version"
    mv "$stage" "$VERSIONS_DIR/$version"
  fi
  trap - EXIT

  # One rename switches every file at once. The version before stays, for
  # launch.sh to fall back to, and the trial marks this one as unproven
  # until a run of it verifies a record or ends well.
  echo "$current" > "$SELF/previous.new" && mv -f "$SELF/previous.new" "$SELF/previous"
  echo "$version 0" > "$SELF/trial.new" && mv -f "$SELF/trial.new" "$SELF/trial"
  ln -sfn "$VERSIONS_DIR/$version" "$INSTALL_LINK.new"
  mv -T "$INSTALL_LINK.new" "$INSTALL_LINK"
  say "installed the deployer's files, version $version, from the record; the next run uses them. Kept for a fallback: $current"
  units "$VERSIONS_DIR/$version" "$VERSIONS_DIR/$current"
  prune "$version" "$current"
}

case "${1:-}" in
  install) [ $# -eq 3 ] || die "usage: self-install.sh install DIR VERSION"; install_version "$2" "$3" ;;
  units) [ $# -le 2 ] || die "usage: self-install.sh units [ROOT]"; units "${2:-$(readlink -f "$INSTALL_LINK")}" ;;
  *) die "usage: self-install.sh install DIR VERSION | units [ROOT]" ;;
esac
