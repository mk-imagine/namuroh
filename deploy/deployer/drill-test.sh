#!/bin/sh
# shellcheck disable=SC2329,SC2016 # helpers run through check; $1 and $2 are the inner shell's
# Tests drill.sh's cleanup with a stand-in for Oracle's CLI, offline: a
# database left in namuroh-drill (a delete that fails) fails the run at its
# start, and again at its end, posting drill_ok 0 either way; a delete that
# works leaves nothing to report; a missing data-volume folder, where a pass
# is recorded (#165), fails the run before its first cleanup. Then whole
# runs, with stand-ins for Docker (the checks), curl, chown and install too,
# for the dump password's version (#169): a dump made before a rotation
# opens with the version it names, not the current one; an unlabeled dump
# falls back to the current version, saying so, and fails if that's the
# wrong one. Every run records its result, 1 or 0, in the data volume's
# drill-result, for the hourly check to post until the next run; with no
# data-volume folder, nowhere. A run systemd stops (SIGTERM, then SIGKILL
# while its database still deletes) leaves no work folder, and so none of
# its secrets, behind; one killed outright (SIGKILL, no cleanup) leaves it
# in the unit's runtime folder alone, which systemd removes however a run
# ends. No container can change what root later reads or writes: each check
# gets only the files it reads, each alone and read-only, and out/; Keycloak
# its password, read-only; the secrets stay root's. A container that makes
# root's secrets links, where it can, gets root to read, write and chown
# nothing through them; one that leaves the dump's label as a link fails the
# run, the link not followed. What the checks do on a database runs only on
# the VM (deploy/README.md, The restore drill). Needs python3 and flock.
set -eu
cd "$(dirname "$0")"
HERE="$(pwd)"
WORK="$(mktemp -d)"
# shellcheck disable=SC2064 # expand now: the folder to remove is this one
trap "rm -rf '${WORK:?}'" EXIT
failures=0
check() { label="$1"; shift; if "$@"; then echo "PASS: $label"; else echo "FAIL: $label"; failures=$((failures + 1)); fi; }

# The stand-in: STUB/db holds a database's OCID while it exists; STUB/stuck
# makes its delete fail; STUB/kill makes it SIGKILL the drill (STUB/pid), as
# systemd does a stopped run's TimeoutStopSec after its SIGTERM; each
# drill_ok posted goes to STUB/posts.
mkdir "$WORK/stub" "$WORK/state" "$WORK/data" "$WORK/run"
cat > "$WORK/oci" <<'SH'
#!/bin/sh
case "$*" in
  *"autonomous-database list"*)
    if [ -f "$STUB/db" ]; then printf '{"data": [{"id": "%s", "lifecycle-state": "AVAILABLE"}]}\n' "$(cat "$STUB/db")"
    else echo '{"data": []}'; fi ;;
  *"autonomous-database delete"*)
    if [ -f "$STUB/kill" ]; then kill -KILL "$(cat "$STUB/pid")"; exit 1; fi
    if [ -f "$STUB/stuck" ]; then echo FAILED; else rm -f "$STUB/db"; echo SUCCEEDED; fi ;;
  *"metric-data post"*)
    echo "$*" | sed -n 's/.*"value": \([0-9]*\).*/\1/p' >> "$STUB/posts" ;;
  # Vault: each version of NAME is NAME-v<number>; STUB/current is current.
  *"get-secret-bundle-by-name"*)
    name="$(echo "$*" | sed -n 's/.*--secret-name \([^ ]*\).*/\1/p')"
    v="$(echo "$*" | sed -n 's/.*--version-number \([0-9]*\).*/\1/p')"
    v="${v:-$(cat "$STUB/current")}"
    echo "$v" >> "$STUB/read-$name"
    printf '{"data": {"version-number": %s, "secret-bundle-content": {"content-type": "BASE64", "content": "%s"}}}\n' \
      "$v" "$(printf '%s-v%s' "$name" "$v" | base64)" ;;
  *"autonomous-database create"*)
    cat > /dev/null; echo ocid1.autonomousdatabase.oc1..drill > "$STUB/db"
    echo '{"data": {"connection-strings": {"profiles": [{"consumer-group": "LOW", "tls-authentication": "SERVER", "protocol": "TCPS", "host-format": "FQDN", "syntax-format": "LONG", "value": "(description=x)"}]}}}' ;;
  *) echo "stand-in: unexpected $*" >&2; exit 1 ;;
esac
SH
chmod +x "$WORK/oci"
printf 'STATE_DIR=%s\nDATA_STATE_DIR=%s\nSETTINGS_FILE=%s\nVAULT_ID=ocid1.vault.oc1..x\nOCI_REGION=us-sanjose-1\nCOMPARTMENT_ID=ocid1.compartment.oc1..x\nDRILL_COMPARTMENT_ID=ocid1.compartment.oc1..d\nPUBLIC_IP=192.0.2.1\n' \
  "$WORK/state" "$WORK/data" "$WORK/settings.env" > "$WORK/deployer.env"
: > "$WORK/settings.env"

# No release is deployed in these runs, so each one stops right after its
# first cleanup, and its end runs the second.
run() { rm -f "$WORK/stub/posts"
  DEPLOYER_ENV="$WORK/deployer.env" OCI_CLI="$WORK/oci" STUB="$WORK/stub" DRILL_WORK_BASE="$WORK/run" \
    "$HERE/drill.sh" > "$WORK/out" 2>&1; }
said() { grep -q "$1" "$WORK/out"; }
posted() { [ "$(cat "$WORK/stub/posts" 2>/dev/null)" = "$1" ]; }

result_is() { [ "$(cat "$WORK/data/drill-result" 2>/dev/null)" = "$1" ]; }
run || true
check "an empty namuroh-drill: nothing left reported" sh -c '! grep -q "still" "$1/out"' sh "$WORK"
check "  ... and the run (with no release) fails, posting 0" posted 0
check "  ... recording 0 for the hourly check" result_is 0

echo ocid1.autonomousdatabase.oc1..old > "$WORK/stub/db"
run || true
check "an earlier run's database, deleted: nothing left reported" sh -c '! grep -q "still" "$1/out"' sh "$WORK"
check "  ... and it's gone" test ! -e "$WORK/stub/db"

echo ocid1.autonomousdatabase.oc1..stuck > "$WORK/stub/db"; touch "$WORK/stub/stuck"
check "a database whose delete fails: the run fails" sh -c '! DEPLOYER_ENV="$1/deployer.env" OCI_CLI="$1/oci" STUB="$1/stub" DRILL_WORK_BASE="$1/run" "$2/drill.sh" > "$1/out" 2>&1' sh "$WORK" "$HERE"
check "  ... at its start, naming it" said "still holds what an earlier run left.*oc1..stuck"
check "  ... and again at its end" said "still in namuroh-drill after the cleanup.*oc1..stuck"
check "  ... posting drill_ok 0" sh -c 'grep -qx 0 "$1/stub/posts" && ! grep -qx 1 "$1/stub/posts"' sh "$WORK"
rm -rf "$WORK/stub/stuck" "$WORK/stub/db" "$WORK/data"
run || true
check "no data-volume folder (the volume isn't mounted): the run says so" said "no $WORK/data, where a pass is recorded: is the data volume mounted"
check "  ... before its first cleanup" sh -c '! grep -q "deleting what an earlier run left" "$1/out"' sh "$WORK"
check "  ... posting drill_ok 0" posted 0
check "  ... and recording nothing, on the boot volume or elsewhere" sh -c 'test ! -e "$1/data" && test ! -e "$1/state/drill-passed" && test ! -e "$1/state/drill-result"' sh "$WORK"
check "no work folder left behind" sh -c '[ -z "$(ls -A "$1/run")" ]' sh "$WORK"

# Whole runs (#169). The stand-in Docker plays drill.py's steps on what its
# container would see, through each -v SRC:DST[:ro] it's given, and records
# each mount in STUB/mounts (STEP, file or folder, ro or rw, SRC, DST): fetch
# writes the newest dump's label (STUB/label, if any); restore passes only
# with the password that made it (STUB/made: db-backup-dump-v<that>), and
# with STUB/stop, systemd stops the run there: SIGTERM to the drill, its
# parent, whose PID goes to STUB/pid; with STUB/killnow, the drill is killed
# there outright (SIGKILL), as the OOM killer does; and Keycloak's server
# keeps the password it was given in STUB/kc-password. A hostile container
# (STUB/hostile-secrets) turns each of root's secrets it can write, and the
# names root writes next, into links to STUB/roots, a file of root's; another
# (STUB/hostile-out) leaves the dump's label as a link to STUB/elsewhere.json.
# The stand-in chown records each path it's given in STUB/chowned, and
# whether it's a link.
mkdir -p "$WORK/bin" "$WORK/data" "$WORK/state/records/abc"
echo "ghcr.io/x/namuroh-release@sha256:abc" > "$WORK/state/current"
printf 'migrate img-migrate\nkeycloak img-keycloak\n' > "$WORK/state/records/abc/deploying"
cat > "$WORK/bin/docker" <<'SH'
#!/bin/sh
mounts=""; prev=""; step=""
for a in "$@"; do
  [ "$prev" = -v ] && mounts="$mounts $a"
  [ "$prev" = /drill/drill.py ] && step="$a"
  prev="$a"
done
case "$*" in "run -d "*) step=server ;; esac
# host P: the host's path for the container's path P, through its mount.
host() {
  for m in $mounts; do
    src="${m%%:*}" rest="${m#*:}"; dst="${rest%%:*}"
    case "$1" in "$dst") echo "$src"; return ;; "$dst"/*) echo "$src${1#"$dst"}"; return ;; esac
  done
}
for m in $mounts; do
  src="${m%%:*}" rest="${m#*:}"; dst="${rest%%:*}"
  kind=file; [ -d "$src" ] && kind=folder
  mode=rw; [ "${rest#"$dst"}" = ":ro" ] && mode=ro
  echo "$step $kind $mode $src $dst" >> "$STUB/mounts"
  # What a container can change is what it gets read-write.
  if [ -f "$STUB/hostile-secrets" ] && [ "$mode" = rw ] && [ "$kind" = folder ]; then
    for d in "$src/secrets" "$src"; do
      [ -d "$d" ] && [ "${d##*/}" = secrets ] || continue
      for f in "$d"/* "$d/dump-password" "$d/dump-password.version"; do ln -sfn "$STUB/roots" "$f"; done
    done
  fi
done
case "$step" in
  fetch)
    # The work folder's and its secrets/'s modes, while a container runs.
    w="$(host /work/drill.env)"; w="${w%/drill.env}"
    stat -c %a "$w" "$w/secrets" | tr "\n" " " > "$STUB/modes"
    label="null"; [ -f "$STUB/label" ] && label="$(cat "$STUB/label")"
    printf '{"name": "namuroh-2026-12-16T11-30-00Z.dmp", "version": %s}\n' "$label" > "$(host /work/out)/dump.json"
    if [ -f "$STUB/hostile-out" ]; then ln -sfn "$STUB/elsewhere.json" "$(host /work/out)/dump.json"; fi ;;
  restore)
    if [ -f "$STUB/stop" ]; then echo "$PPID" > "$STUB/pid"; kill -TERM "$PPID"; exit 1; fi
    if [ -f "$STUB/killnow" ]; then kill -KILL "$PPID"; exit 1; fi
    pw="$(cat "$(host /work/secrets/dump-password)")"
    echo "$pw" > "$STUB/opened"
    [ "$pw" = "db-backup-dump-v$(cat "$STUB/made")" ] ||
      { echo "FAIL the import: ORA-39176: decryption password is incorrect"; exit 1; } ;;
  server) cat "$(host /run/secrets/db-svc-keycloak-runtime)" > "$STUB/kc-password" ;;
  *) ;;
esac
SH
printf '#!/bin/sh\necho "{\\"keys\\": []}"\n' > "$WORK/bin/curl"
cat > "$WORK/bin/chown" <<'SH'
#!/bin/sh
for a in "$@"; do
  case "$a" in -*|[0-9]*) ;; *) if [ -L "$a" ]; then echo "link $a"; else echo "path $a"; fi >> "$STUB/chowned" ;; esac
done
SH
printf '#!/bin/sh\nwhile [ $# -gt 2 ]; do shift; done\ncp "$1" "$2"\n' > "$WORK/bin/install"
chmod +x "$WORK/bin/"*
whole() { rm -f "$WORK/stub/posts" "$WORK/stub/opened" "$WORK/stub/read-db-backup-dump" "$WORK/data/drill-passed" \
    "$WORK/stub/mounts" "$WORK/stub/chowned" "$WORK/stub/kc-password"
  PATH="$WORK/bin:$PATH" DEPLOYER_ENV="$WORK/deployer.env" OCI_CLI="$WORK/oci" STUB="$WORK/stub" \
    DRILL_WORK_BASE="$WORK/run" "$HERE/drill.sh" > "$WORK/out" 2>&1; }
fails() { ! "$@"; }
opened() { [ "$(cat "$WORK/stub/opened" 2>/dev/null)" = "$1" ]; }

echo 3 > "$WORK/stub/current"; echo 2 > "$WORK/stub/made"; echo 2 > "$WORK/stub/label"
check "a dump made before a rotation (version 2, current 3): the drill passes" whole
check "  ... saying which version it names" said "names the dump password's version 2 (current: 3)"
check "  ... opening it with version 2, read by its number" opened db-backup-dump-v2
check "  ... after the current one, for the copy's runner" \
  sh -c '[ "$(tr "\n" " " < "$1/stub/read-db-backup-dump")" = "3 2 " ]' sh "$WORK"
check "  ... posting drill_ok 1, and recording the pass" sh -c 'grep -qx 1 "$1/stub/posts" && test -s "$1/data/drill-passed"' sh "$WORK"
check "  ... and its result, 1, for the hourly check" result_is 1

# What that run's containers got (STUB/mounts: STEP KIND MODE SRC DST).
checks_mounts() { grep -E "^(fetch|restore|keycloak) " "$WORK/stub/mounts" 2>/dev/null; }
files_ro_but_out() { checks_mounts >/dev/null && ! checks_mounts | grep -v " /work/out$" | grep -vq "^[a-z]* file ro "; }
out_alone_rw() { [ "$(checks_mounts | grep -c "^[a-z]* folder rw [^ ]*/out /work/out$")" -eq 3 ]; }
secrets_of() { grep "^$1 " "$WORK/stub/mounts" 2>/dev/null | sed -n 's|.* /work/secrets/||p' | tr "\n" " "; }
check "  ... each check's container getting files alone, each read-only" files_ro_but_out
check "  ... and out/, for its results, the one folder it can write" out_alone_rw
check "  ... each only the secrets it reads: the Keycloak check its admin's alone" \
  sh -c '[ "$(grep "^keycloak " "$1/stub/mounts" | sed -n "s|.* /work/secrets/||p")" = keycloak-bootstrap-admin ]' sh "$WORK"
check "  ... and the dump password the restore alone" \
  sh -c 'case " $1 $2 " in *" dump-password "*) exit 1 ;; esac; case " $3 " in *" dump-password "*) ;; *) exit 1 ;; esac' \
  sh "$(secrets_of fetch)" "$(secrets_of keycloak)" "$(secrets_of restore)"
check "  ... Keycloak its password, root's own file, read-only" \
  grep -q "^server file ro [^ ]*/secrets/db-svc-keycloak-runtime /run/secrets/db-svc-keycloak-runtime$" "$WORK/stub/mounts"
check "  ... the secrets staying root's: chown on out/ alone" sh -c '[ "$(sed "s|.*/||" "$1/stub/chowned")" = out ]' sh "$WORK"
check "  ... the work folder, and its secrets/, root's alone (0700) while a container runs" \
  sh -c '[ "$(cat "$1/stub/modes")" = "700 700 " ]' sh "$WORK"

rm -f "$WORK/stub/label"; echo 3 > "$WORK/stub/made"
check "an unlabeled dump (made before #169), made with the current version: passes" whole
check "  ... saying it falls back to the current one" said "names no password version: made before dumps named theirs (#169), so trying the current one, 3"
check "  ... opening it with version 3" opened db-backup-dump-v3

echo 2 > "$WORK/stub/made"
check "an unlabeled dump made with an older version: the drill fails" fails whole
check "  ... with the import's ORA-39176" said "ORA-39176"
check "  ... posting drill_ok 0" posted 0
check "  ... and its result, 0, replacing the pass's 1" result_is 0
check "no work folder left behind, after whole runs either" sh -c '[ -z "$(ls -A "$1/run")" ]' sh "$WORK"

# A container that tries to change what root later reads or writes: every
# secret of root's it can write, and the names root writes next, made links
# to a file of root's. Root must not read, write or chown through them.
echo "ROOT-ONLY contents" > "$WORK/stub/roots"; touch "$WORK/stub/hostile-secrets"
echo 2 > "$WORK/stub/label"; echo 2 > "$WORK/stub/made"
check "a container that makes root's secrets links to a file of root's, where it can: the drill passes" whole
check "  ... root writing nothing through them: that file as it was" \
  sh -c '[ "$(cat "$1/stub/roots")" = "ROOT-ONLY contents" ]' sh "$WORK"
check "  ... reading nothing through them: none of it in the log" fails said "ROOT-ONLY"
check "  ... chowning nothing through them" sh -c '! grep -q "^link " "$1/stub/chowned"' sh "$WORK"
check "  ... Keycloak getting its own password, not that file" \
  sh -c '[ "$(cat "$1/stub/kc-password" 2>/dev/null)" = db-svc-keycloak-runtime-v3 ]' sh "$WORK"
rm -f "$WORK/stub/hostile-secrets"

# A container that leaves the dump's label, the one file root reads that a
# container wrote, as a link to another label, of a version it chose.
printf '{"name": "namuroh-2026-12-16T11-30-00Z.dmp", "version": 7}\n' > "$WORK/stub/elsewhere.json"
touch "$WORK/stub/hostile-out"; echo 7 > "$WORK/stub/made"
check "a container that leaves the dump's label as a link: the drill fails" fails whole
check "  ... not following it" said "out/dump.json: .*a link, not followed"
check "  ... reading no version it names from Vault" sh -c '! grep -qx 7 "$1/stub/read-db-backup-dump"' sh "$WORK"
rm -f "$WORK/stub/hostile-out"

# Stopped (at TimeoutStartSec, or by hand): SIGTERM during the restore, which
# runs the cleanup, then SIGKILL while that waits on the database's delete.
touch "$WORK/stub/stop" "$WORK/stub/kill"
check "a run stopped during the restore, then killed while its database deletes, fails" fails whole
check "  ... killed in the cleanup, at the database's delete" said "deleting ocid1.autonomousdatabase.oc1..drill"
check "  ... with no work folder left behind, so none of its secrets" sh -c '[ -z "$(ls -A "$1/run")" ]' sh "$WORK"
rm -f "$WORK/stub/stop" "$WORK/stub/kill" "$WORK/stub/pid"

# Killed outright (the OOM killer, or systemctl kill -s KILL): no SIGTERM,
# so no cleanup of the drill's own. Under systemd, its work folder is in the
# unit's runtime folder (RUNTIME_DIRECTORY), which systemd removes however
# the run ends.
unit="$HERE/namuroh-drill.service"
check "the drill's unit has systemd remove its runtime folder, root's alone, however a run ends" \
  sh -c 'grep -qx "RuntimeDirectory=namuroh-drill" "$1" && grep -qx "RuntimeDirectoryMode=0700" "$1"' sh "$unit"
mkdir -m 700 "$WORK/rt"; touch "$WORK/stub/killnow"
check "a run killed outright during the restore fails" fails env RUNTIME_DIRECTORY="$WORK/rt" sh -c '
  rm -f "$1/stub/posts"
  PATH="$1/bin:$PATH" DEPLOYER_ENV="$1/deployer.env" OCI_CLI="$1/oci" STUB="$1/stub" DRILL_WORK_BASE="$1/run" \
    "$2/drill.sh" > "$1/out" 2>&1' sh "$WORK" "$HERE"
check "  ... its work folder, with its secrets, in the runtime folder systemd removes, nowhere else" sh -c '
  [ -z "$(ls -A "$1/run")" ] && set -- "$1"/rt/namuroh-drill.* && [ $# -eq 1 ] && [ -f "$1/secrets/db-backup-dump" ]' sh "$WORK"
rm -rf "$WORK/stub/killnow" "$WORK/stub/db" "${WORK:?}/rt"

[ "$failures" -eq 0 ] && echo "ALL PASS" || echo "$failures FAILED"
exit "$failures"
