#!/bin/sh
# Starts the deployer for its unit (namuroh-deployer.service), and falls back
# when a version a release installed fails (#233). Installed by hand only,
# at /opt/namuroh-deployer/launch.sh, by infra/client/send-deployer.sh: never
# from a release, so a broken release can't break the fallback too.
#
#   launch.sh [ARGS...]   runs INSTALL_LINK's deployer.sh with ARGS
#
# A version self-install.sh installed is on trial (STATE_DIR/self/trial,
# "VERSION COUNT") until a run of it verifies a record or ends well. Each
# run of it that fails first counts; at TRIAL_RUNS (3) in a row, this points
# INSTALL_LINK back at the version before (STATE_DIR/self/previous), by one
# rename, under the deploy lock, and adds the failed one to
# STATE_DIR/self/bad, which the deployer won't install again. A run that
# found the lock taken (exit 75) counts for nothing, nor does the run that
# installed the trial version: that was the older version's.
#
# The unit's pass (no ARGS) that found the lock taken, as during a deploy by
# hand, skipped: it ends well, exit 0, so the unit doesn't show failed
# (#164). A command given as ARGS that found it taken keeps its 75: what
# was asked wasn't done.
set -u
ENV_FILE="${DEPLOYER_ENV:-/etc/namuroh/deployer.env}"
[ -r "$ENV_FILE" ] || { echo "launch: no settings at $ENV_FILE" >&2; exit 2; }
set -a
# shellcheck disable=SC1090 # the settings file is the VM's
. "$ENV_FILE"
set +a
: "${STATE_DIR:?}" "${INSTALL_LINK:?}"
TRIAL_RUNS="${TRIAL_RUNS:-3}"
SELF="$STATE_DIR/self"
say() { echo "launch: $*" >&2; }

# The version this run is, read before it runs: the run may install another.
ran="$(readlink -f "$INSTALL_LINK")" || { say "$INSTALL_LINK leads nowhere: run send-deployer.sh"; exit 1; }
rc=0
"$ran/deploy/deployer/deployer.sh" "$@" || rc=$?
if [ "$rc" -eq 75 ] && [ $# -eq 0 ]; then
  say "another deploy holds the lock, so this pass skipped; not a failure, and not counted toward a trial"
  exit 0
fi

trial="$(cat "$SELF/trial" 2>/dev/null || true)"
version="${trial%% *}" count="${trial#* }"
[ -n "$trial" ] && [ "$version" = "${ran##*/}" ] || exit "$rc"
case "$rc" in
  0) rm -f "$SELF/trial"; say "version $version ended well: it works, so no fallback"; exit 0 ;;
  75) exit "$rc" ;;
esac
case "$count" in ''|*[!0-9]*) count=0 ;; esac
count=$((count + 1))
if [ "$count" -lt "$TRIAL_RUNS" ]; then
  echo "$version $count" > "$SELF/trial.new" && mv -f "$SELF/trial.new" "$SELF/trial"
  say "the deployer's new version, $version, failed (exit $rc): $count of $TRIAL_RUNS runs before it falls back"
  exit "$rc"
fi

previous="$(cat "$SELF/previous" 2>/dev/null || true)"
back="${ran%/*}/$previous"
if [ -z "$previous" ] || [ "$previous" = "$version" ] || [ ! -f "$back/deploy/deployer/deployer.sh" ]; then
  say "the deployer's new version, $version, failed $count runs in a row, and there's no version before it to fall back to: run send-deployer.sh (deploy/README.md)"
  exit "$rc"
fi
exec 9>"$STATE_DIR/lock"
flock -w 600 9 || { say "couldn't take the deploy lock to fall back; the next run tries again"; exit "$rc"; }
# Still the same trial, now that the lock is ours.
[ "$(cat "$SELF/trial" 2>/dev/null || true)" = "$version $((count - 1))" ] || exit "$rc"
echo "$version" >> "$SELF/bad"
ln -sfn "$back" "$INSTALL_LINK.new"
mv -T "$INSTALL_LINK.new" "$INSTALL_LINK"
rm -f "$SELF/trial"
say "FALLBACK: the deployer's new version, $version, failed $count runs in a row, so $INSTALL_LINK is back on $previous. $version won't be installed again while $SELF/bad names it (deploy/README.md, \"The deployer's own files\")"
exit "$rc"
