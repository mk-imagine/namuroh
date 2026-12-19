#!/bin/sh
# The deployer's own files in a release record (#233): the folder deployer/,
# beside release.json and the compose file, signed with the record.
#
#   deployer-files.sh pack ROOT DEST   copies the files ROOT's
#                                      deploy/deployer/files.txt lists into
#                                      DEST, an empty folder, by their paths,
#                                      with their modes, and writes
#                                      DEST/files.sha256; prints the version
#   deployer-files.sh check DIR        checks that DIR holds exactly the files
#                                      DIR/files.sha256 lists, each matching
#                                      its digest; prints the version
#
# files.sha256 holds "MODE SHA256 PATH" lines, in files.txt's order. The
# version is files.sha256's own SHA-256: the same files, the same version,
# from a release record or from a checkout (infra/host/install-deployer.sh).
# Both refuse a path outside deploy/deployer/ and tools/release/, a folder
# below those, a mode but 644 or 755, a key (the trust root stays out of
# the record), and the files only send-deployer.sh installs: the deployer's
# own unit and timer, and launch.sh. Run by record.sh, by the deployer
# before it installs a record's files (self-install.sh), and by
# install-deployer.sh. POSIX sh and coreutils only.
set -eu
export LC_ALL=C
die() { echo "deployer-files.sh: $*" >&2; exit 1; }
# What the deployer can't run without, so no record may leave it out.
REQUIRED="deploy/deployer/deployer.sh deploy/deployer/plan.py deploy/deployer/self-install.sh
tools/release/verify.sh tools/release/cosign.sh tools/release/crane.sh tools/release/deployer-files.sh"

allowed() { # MODE PATH
  case "$1" in 644|755) ;; *) die "$2: mode $1, not 644 or 755" ;; esac
  printf '%s\n' "$2" | grep -Eqx '(deploy/deployer|tools/release)/[A-Za-z0-9][A-Za-z0-9._-]*' ||
    die "not a path the deployer installs: $2"
  case "${2##*/}" in
    *.pub|*.key|*.pem|*.crt)
      die "$2: no key in a release record; the release key's public half, the trust root, is installed by hand (send-deployer.sh)" ;;
    namuroh-deployer.service|namuroh-deployer.timer|launch.sh)
      die "$2: installed by hand only (send-deployer.sh), never by a release" ;;
  esac
}

# The manifest's paths: each once, and every required one.
whole() { # MANIFEST
  dup="$(cut -d' ' -f3 "$1" | sort | uniq -d)"
  [ -z "$dup" ] || die "listed twice: $dup"
  for r in $REQUIRED; do
    cut -d' ' -f3 "$1" | grep -qxF "$r" || die "$r is missing: the deployer can't run without it"
  done
}

digest() { sha256sum < "$1" | cut -c1-64; }

check() { # DIR
  dir="$1" m="$1/files.sha256"
  [ -f "$m" ] && [ ! -L "$m" ] || die "no files.sha256 in $dir"
  [ -s "$m" ] || die "$m is empty"
  while read -r mode sum path extra; do
    [ -z "$extra" ] || die "not MODE SHA256 PATH: $mode $sum $path $extra"
    allowed "$mode" "$path"
    printf '%s\n' "$sum" | grep -Eqx '[0-9a-f]{64}' || die "$path: not a SHA-256: $sum"
    [ -f "$dir/$path" ] && [ ! -L "$dir/$path" ] || die "$path is missing, or not a plain file"
    [ "$(digest "$dir/$path")" = "$sum" ] || die "$path doesn't match files.sha256: altered"
  done < "$m"
  whole "$m"
  # Nothing but what it lists.
  listed="$(mktemp)"
  (cut -d' ' -f3 "$m"; echo files.sha256) | sort > "$listed"
  extra="$( (cd "$dir" && find . ! -type d) | sed 's|^\./||' | sort | comm -23 - "$listed")"
  rm -f "$listed"
  [ -z "$extra" ] || die "files.sha256 doesn't list: $(echo "$extra" | tr '\n' ' ')"
  digest "$m"
}

pack() { # ROOT DEST
  root="$1" dest="$2" list="$1/deploy/deployer/files.txt"
  [ -f "$list" ] || die "no $list"
  [ -d "$dest" ] && [ -z "$(ls -A "$dest")" ] || die "$dest isn't an empty folder"
  grep -Ev '^[[:space:]]*(#|$)' "$list" > "$dest/.list" || true
  while read -r mode path extra; do
    [ -z "$extra" ] || die "files.txt: not MODE PATH: $mode $path $extra"
    allowed "$mode" "$path"
    [ -f "$root/$path" ] && [ ! -L "$root/$path" ] || die "files.txt lists $path, which isn't a file in $root"
    mkdir -p "$dest/${path%/*}"
    cp "$root/$path" "$dest/$path"
    chmod "$mode" "$dest/$path"
    echo "$mode $(digest "$dest/$path") $path"
  done < "$dest/.list" > "$dest/.manifest"
  rm -f "$dest/.list"
  mv "$dest/.manifest" "$dest/files.sha256"
  check "$dest"
}

case "${1:-}" in
  pack) [ $# -eq 3 ] || die "usage: deployer-files.sh pack ROOT DEST"; pack "$2" "$3" ;;
  check) [ $# -eq 2 ] || die "usage: deployer-files.sh check DIR"; check "$2" ;;
  *) die "usage: deployer-files.sh pack ROOT DEST | check DIR" ;;
esac
