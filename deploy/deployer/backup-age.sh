#!/bin/sh
# The backups' outside check (ADR 0009, #50; ADR 0015): the newest dump's age,
# in hours, posted as the metric backup_age_hours (source backup-check), for
# the alarm "no recent backup" (infra/alerts.tf). It also posts the restore
# drill's and the keep-alive's ages, Keycloak's index check, Keycloak's
# memory, the ages of quake watch's data and the lottery's jackpots, whether
# the lottery's job has stopped, and the certificates' lifetime left, below.
# systemd runs it hourly as root (namuroh-backup-check.timer), beside the
# deployer, with its settings.
#
# It lists the bucket's nightly/ and monthly/ through the VM's instance
# principal, which may inspect the bucket (names and times) but not read a
# dump. No dump at all posts 9999, so the alarm fires; a listing that fails
# posts nothing, so the alarm for a silent check fires instead. Not
# pre-upgrade/ (#206): a backup of Keycloak's schema alone, before an
# upgrade, would hide a nightly job that stopped.
#
# OCI_CLI replaces Oracle's CLI in Docker, and HEARTBEAT_FILE collects what
# would be posted, for tests (backup-age-test.sh).
set -eu
HERE="$(cd "$(dirname "$0")" && pwd -P)"
ENV_FILE="${DEPLOYER_ENV:-/etc/namuroh/deployer.env}"
[ -r "$ENV_FILE" ] || { echo "backup-age: no settings at $ENV_FILE" >&2; exit 2; }
set -a
# shellcheck disable=SC1090 # the settings file is the VM's
. "$ENV_FILE"
set +a
: "${SETTINGS_FILE:?}"
OCI_CLI_IMAGE="$(sed -n 's/^OCI_CLI_IMAGE="\(.*\)"$/\1/p' "$HERE/deployer.sh")"

uri="$(sed -n 's/^BACKUP_BUCKET_URI=//p' "$SETTINGS_FILE" | tail -1)"
ns="$(printf '%s' "$uri" | sed -n 's#^https://objectstorage\.[a-z0-9-]*\.oraclecloud\.com/n/\([a-z0-9]*\)/b/\([A-Za-z0-9._-]*\)/o/$#\1#p')"
bucket="$(printf '%s' "$uri" | sed -n 's#^https://objectstorage\.[a-z0-9-]*\.oraclecloud\.com/n/\([a-z0-9]*\)/b/\([A-Za-z0-9._-]*\)/o/$#\2#p')"
[ -n "$ns" ] && [ -n "$bucket" ] || { echo "backup-age: BACKUP_BUCKET_URI in $SETTINGS_FILE isn't a bucket's URI: '$uri'" >&2; exit 2; }

oci() {
  if [ -n "${OCI_CLI:-}" ]; then "$OCI_CLI" "$@"
  else docker run --rm --network host "$OCI_CLI_IMAGE" "$@"; fi
}
list() {
  oci os object list --auth instance_principal ${OCI_REGION:+--region "$OCI_REGION"} \
    --namespace "$ns" --bucket-name "$bucket" --prefix "$1" --fields timeCreated --all
}

work="$(mktemp -d)"
# shellcheck disable=SC2064 # expand now: the folder to remove is this one
trap "rm -rf '${work:?}'" EXIT
list nightly/ > "$work/nightly.json" || { echo "backup-age: can't list nightly/ in $bucket" >&2; exit 1; }
list monthly/ > "$work/monthly.json" || { echo "backup-age: can't list monthly/ in $bucket" >&2; exit 1; }

age="$(python3 -I - "$work/nightly.json" "$work/monthly.json" <<'PY'
import json, sys
from datetime import datetime, timezone
newest = None
for path in sys.argv[1:]:
    text = open(path).read().strip()
    for o in (json.loads(text).get("data", []) if text else []):
        if o.get("name", "").endswith(".dmp") and o.get("time-created"):
            t = datetime.fromisoformat(o["time-created"].replace("Z", "+00:00"))
            newest = t if newest is None or t > newest else newest
print(9999 if newest is None else round((datetime.now(timezone.utc) - newest).total_seconds() / 3600, 1))
PY
)"
echo "backup-age: the newest backup is $age hours old"

# The restore drill's age, in days (ADR 0009, #51): since the last passing
# drill (drill.sh writes DATA_STATE_DIR/drill-passed), or, before the first,
# since the drill was installed (DATA_STATE_DIR/drill-installed), so a drill
# that never passes alerts too. Both are on the data volume, so they outlive
# the VM (#165). Neither there, or the folder itself missing (the volume
# isn't mounted: its fstab entry is nofail), posts 9999, so the alarm fires,
# never an age counted from something else.
drill_age=""
if [ -n "${DATA_STATE_DIR:-}" ]; then
  since="$(cat "$DATA_STATE_DIR/drill-passed" 2>/dev/null || cat "$DATA_STATE_DIR/drill-installed" 2>/dev/null || true)"
  case "$since" in
    ''|*[!0-9]*)
      drill_age=9999
      if [ -d "$DATA_STATE_DIR" ]; then
        echo "backup-age: no drill time in $DATA_STATE_DIR (drill-passed, drill-installed): posting 9999" >&2
      else
        echo "backup-age: no $DATA_STATE_DIR: is the data volume mounted at /data? Posting 9999 for the drill's age" >&2
      fi ;;
    *) drill_age="$(( ($(date -u +%s) - since) / 86400 ))"
       echo "backup-age: the last passing drill was $drill_age days ago" ;;
  esac
fi

# The last drill's result (ADR 0009): drill.sh writes 1 or 0 to
# DATA_STATE_DIR/drill-result at the end of each run, and this posts it
# every hour as drill_last_ok, so the alarm "the restore drill failed"
# stays firing until a drill passes, instead of clearing an hour after the
# drill's own single post. None yet (no drill since this was installed),
# or the folder missing, posts nothing: drill_age_days covers both.
# Anything but 0 or 1 posts 0.
drill_last=""
if [ -n "${DATA_STATE_DIR:-}" ] && [ -f "$DATA_STATE_DIR/drill-result" ]; then
  drill_last="$(cat "$DATA_STATE_DIR/drill-result" 2>/dev/null || true)"
  case "$drill_last" in
    1) echo "backup-age: the last drill passed" ;;
    0) echo "backup-age: the last drill FAILED" ;;
    *) echo "backup-age: $DATA_STATE_DIR/drill-result holds neither 0 nor 1: posting 0" >&2; drill_last=0 ;;
  esac
fi

# Keycloak's index check (ADR 0004, #142): once the runtime Keycloak starts,
# it compares its schema's indexes with its changelogs, in the background,
# and logs a warning for each one missing, or one that's invalid, or that it
# couldn't check at all. A pass logs nothing, and nothing says when the check
# ended, so this reads the running container's log since its start, every
# hour: any of those warnings posts keycloak_indexes_ok 0, else 1. A check
# still running reads as 1 until the next hour. A 0 sticks for that start
# (STATE_DIR/keycloak-indexes), so the warning rotating out of Docker's log
# never clears it; only a new start, which checks again, does. No running
# Keycloak posts nothing: there's no check to report, and the runtime
# Keycloak is stopped during each deploy's owner run on purpose.
# DOCKER_CLI replaces Docker's CLI, for tests.
dkr() { if [ -n "${DOCKER_CLI:-}" ]; then "$DOCKER_CLI" "$@"; else docker "$@"; fi; }
indexes_ok=""
kc="$(dkr ps -q --filter "label=com.docker.compose.project=${PROJECT:-namuroh}" \
  --filter label=com.docker.compose.service=keycloak 2>/dev/null | head -1)" || kc=""
start=""; pid=""; restarts_now=""
if [ -n "$kc" ]; then
  read -r start pid restarts_now <<EOF || true
$(dkr inspect --format '{{.State.StartedAt}} {{.State.Pid}} {{.RestartCount}}' "$kc" 2>/dev/null)
EOF
fi
if [ -z "$start" ]; then
  echo "backup-age: no running Keycloak, so no index check to report"
else
  sticky="${STATE_DIR:+$STATE_DIR/keycloak-indexes}"
  if [ -n "$sticky" ] && [ "$(cat "$sticky" 2>/dev/null)" = "$kc $start 0" ]; then
    indexes_ok=0
  elif ! dkr logs --since "$start" "$kc" > "$work/keycloak.log" 2>&1; then
    echo "backup-age: can't read Keycloak's log" >&2
    indexes_ok=0
  elif grep -qE 'Missing database index|Invalid database index|Unable to check for missing database indexes' "$work/keycloak.log"; then
    indexes_ok=0
    if [ -n "$sticky" ]; then echo "$kc $start 0" > "$sticky"; fi
  else
    indexes_ok=1
  fi
  if [ "$indexes_ok" = 1 ]; then
    echo "backup-age: Keycloak, started $start, reports no index problem"
  else
    echo "backup-age: Keycloak, started $start, reports an index problem: sudo docker logs $kc 2>&1 | grep -E 'database index'" >&2
  fi
fi

# Keycloak's memory (ADR 0004, #24), from the same running container:
# - keycloak_heap_live_ratio: the retained heap (Micrometer's
#   jvm_gc_live_data_size_bytes, the old generation after a collection) over
#   the heap's cap (jvm_gc_max_data_size_bytes, -Xmx);
# - keycloak_anon_ratio: its cgroup's anonymous memory (memory.stat anon)
#   over its limit (memory.max), read from the host;
# - oom_kills: the kernel's OOM kills, in the hour, in the cgroup above
#   Keycloak's: with Docker's systemd driver, system.slice, which holds every
#   container and the host's services. Keycloak's own cgroup is no use: an OOM
#   kill ends its one process, and Docker's restart makes a new cgroup, its
#   count at 0; Docker's OOMKilled is reset by the restart too;
# - keycloak_restarts: Docker's restarts of it, in the hour. The JVM runs
#   with -XX:+ExitOnOutOfMemoryError, so a full heap exits and restarts
#   rather than OOM-killing;
# - keycloak_gc_pause_seconds: the time its JVM spent paused for GC, in the
#   hour (jvm_gc_pause_seconds_sum's increase), and keycloak_full_gcs, its
#   full collections in the hour (action "end of major GC"), apart from those
#   an operator asks for. Micrometer's jvm_gc_pause_seconds_max covers only
#   the last few minutes, so an hourly look would miss nearly every pause.
# The metrics endpoint is on the management port, inside the container only;
# the image has no curl, so bash's /dev/tcp, as the healthcheck does. The
# four counts are increases since the last hour's, kept in STATE_DIR; the
# first run sets them and posts none of them. Each value that can't be read
# is left out, saying why; none, with no running Keycloak.
# PROC_ROOT and CGROUP_ROOT replace /proc and /sys/fs/cgroup, for tests.
heap_ratio=""; anon_ratio=""; oom_kills=""; restarts=""; gc_pause=""; full_gcs=""
# increase NAME KEY NOW: how far the counter NOW has risen since the last
# run's, which STATE_DIR/NAME keeps with its KEY. A new KEY (a new container,
# or a new start) counts from zero, as does a counter that fell (a reboot).
increase() {
  [ -n "${STATE_DIR:-}" ] || return 0
  prev="$(cat "$STATE_DIR/$1" 2>/dev/null || true)"
  echo "$2 $3" > "$STATE_DIR/$1"
  [ -n "$prev" ] || return 0
  printf '%s\n' "$prev" | awk -v key="$2" -v now="$3" \
    '{ if ($1 != key || now + 0 < $2 + 0) print now + 0; else print now - $2 }'
}
if [ -n "$start" ]; then
  PROC_ROOT="${PROC_ROOT:-/proc}"; CGROUP_ROOT="${CGROUP_ROOT:-/sys/fs/cgroup}"
  cg=""
  case "$pid" in ''|0|*[!0-9]*) ;; *) cg="$(sed -n 's/^0::\(\/.*\)$/\1/p' "$PROC_ROOT/$pid/cgroup" 2>/dev/null)" || cg="" ;; esac
  limit="$(cat "$CGROUP_ROOT$cg/memory.max" 2>/dev/null)" || limit=""
  anon="$(sed -n 's/^anon //p' "$CGROUP_ROOT$cg/memory.stat" 2>/dev/null)" || anon=""
  oom_now="$(sed -n 's/^oom_kill //p' "$CGROUP_ROOT$(dirname "$cg")/memory.events" 2>/dev/null)" || oom_now=""
  if [ -z "$cg" ]; then
    echo "backup-age: can't find Keycloak's cgroup (process '$pid')" >&2
  else
    case "$limit:$anon" in
      *[!0-9:]*|:*|*:) echo "backup-age: can't read Keycloak's memory limit and use ('$limit', '$anon'), in $CGROUP_ROOT$cg" >&2 ;;
      *) anon_ratio="$(awk -v a="$anon" -v m="$limit" 'BEGIN { printf "%.3f", a / m }')" ;;
    esac
    case "$oom_now" in
      ''|*[!0-9]*) echo "backup-age: can't read the OOM kills in $CGROUP_ROOT$(dirname "$cg")" >&2 ;;
      *) oom_kills="$(increase oom-kills "$(dirname "$cg")" "$oom_now")" ;;
    esac
  fi
  case "$restarts_now" in
    ''|*[!0-9]*) echo "backup-age: can't read Keycloak's restart count" >&2 ;;
    *) restarts="$(increase keycloak-restarts "$kc" "$restarts_now")" ;;
  esac
  # At most 30 s, so a Keycloak that hangs can't hold up the backup's age.
  if timeout 30 "${DOCKER_CLI:-docker}" exec "$kc" bash -c 'exec 3<>/dev/tcp/127.0.0.1/9000 && printf "GET /metrics HTTP/1.0\r\nHost: localhost\r\n\r\n" >&3 && cat <&3' \
      > "$work/metrics" 2>/dev/null &&
    jvm="$(awk 'NR == 1 && $2 != 200 { exit 1 }
      $1 == "jvm_gc_live_data_size_bytes" { live = $2 }
      $1 == "jvm_gc_max_data_size_bytes" { cap = $2 }
      /^jvm_gc_pause_seconds_sum\{/ { pause += $NF }
      /^jvm_gc_pause_seconds_count\{/ && /action="end of major GC"/ &&
        !/cause="(System\.gc\(\)|Diagnostic Command|Heap Inspection Initiated GC|Heap Dump Initiated GC)"/ { full += $NF }
      END { if (cap == "" || live == "" || cap <= 0) exit 1
            printf "%.3f %.3f %d\n", live / cap, pause, full }' "$work/metrics")"; then
    read -r heap_ratio pause_now full_now <<EOF
$jvm
EOF
    gc_pause="$(increase keycloak-gc-pause "$kc@$start" "$pause_now")"
    full_gcs="$(increase keycloak-full-gcs "$kc@$start" "$full_now")"
  else
    echo "backup-age: can't read Keycloak's metrics on its management port" >&2
  fi
  echo "backup-age: Keycloak's memory: retained heap ${heap_ratio:-?} of its cap, anonymous ${anon_ratio:-?} of its limit; in the hour: ${oom_kills:-?} OOM kills (all containers), ${restarts:-?} restarts, ${gc_pause:-?} s paused for GC, ${full_gcs:-?} full GCs"
fi

# Quake watch's data (ADR 0021, "Alarms on staleness"), from the running
# quakes container:
# - quakes_age_hours: hours since its job last confirmed the data current;
# - quakes_invalid_runs: its runs in a row whose body failed validation.
# The service keeps both in memory and answers on its loopback-only
# listener, so this costs no database session and needs no credential. Its
# image is distroless, with no shell: `docker exec` runs its binary's
# feed-status, which prints one line, "AGE_HOURS INVALID_RUNS", or exits 1
# when it can't say yet (its job hasn't read the state since its start).
# No running quakes container, an answer that fails, or one that isn't that
# line posts neither value, saying why, so a deploy's restart never fires
# the alarm; quakes_silent, an absence alarm, covers a service that stays
# down or can't answer.
quakes_age=""; quakes_invalid=""
qk="$(dkr ps -q --filter "label=com.docker.compose.project=${PROJECT:-namuroh}" \
  --filter label=com.docker.compose.service=quakes 2>/dev/null | head -1)" || qk=""
if [ -z "$qk" ]; then
  echo "backup-age: no running quakes service, so no feed status to report"
# At most 30 s, so a quakes service that hangs can't hold up the backup's age.
elif ! timeout 30 "${DOCKER_CLI:-docker}" exec "$qk" /quakes feed-status > "$work/quakes" 2> "$work/quakes.err"; then
  echo "backup-age: the quakes service can't give its feed status: $(head -c 300 "$work/quakes.err" | tr '\n' ' ')" >&2
elif [ "$(grep -c '' "$work/quakes")" != 1 ] || ! grep -qxE '[0-9]+(\.[0-9]+)? [0-9]+' "$work/quakes"; then
  echo "backup-age: the quakes service's feed status isn't 'AGE_HOURS INVALID_RUNS': '$(head -c 300 "$work/quakes" | tr '\n' ' ')'" >&2
else
  read -r quakes_age quakes_invalid < "$work/quakes"
  echo "backup-age: quake watch's data was last confirmed $quakes_age hours ago; $quakes_invalid invalid runs in a row"
fi

# The lottery's current jackpots (ADR 0025, section 6), from the running
# lottery container:
# - lottery_age_hours: hours since its daily job last read every game's, or
#   since the service started, before the first;
# - lottery_stopped: 1 once the job has stopped itself, at a refusal, a block
#   or an answer it can't trust, until a person clears it; else 0.
# As quake watch's: `docker exec` runs its feed-status, which answers from
# memory and prints one line, "FEED AGE_HOURS STOPPED": `on 13.4 0`, or `off
# 0 0` with the job's switch off. Those zeros are posted, so the stale and
# stopped alarms stay quiet and lottery_silent, an absence alarm, still
# watches the service. No running container, an answer that fails, or a line
# in any other form posts neither value, saying why.
lottery_age=""; lottery_stopped=""
lt="$(dkr ps -q --filter "label=com.docker.compose.project=${PROJECT:-namuroh}" \
  --filter label=com.docker.compose.service=lottery 2>/dev/null | head -1)" || lt=""
if [ -z "$lt" ]; then
  echo "backup-age: no running lottery service, so no feed status to report"
# At most 30 s, so a lottery service that hangs can't hold up the backup's age.
elif ! timeout 30 "${DOCKER_CLI:-docker}" exec "$lt" python -P -m lottery feed-status > "$work/lottery" 2> "$work/lottery.err"; then
  echo "backup-age: the lottery service can't give its feed status: $(head -c 300 "$work/lottery.err" | tr '\n' ' ')" >&2
elif [ "$(grep -c '' "$work/lottery")" != 1 ] || ! grep -qxE 'off 0 0|on [0-9]+(\.[0-9]+)? [01]' "$work/lottery"; then
  echo "backup-age: the lottery service's feed status isn't 'FEED AGE_HOURS STOPPED': '$(head -c 300 "$work/lottery" | tr '\n' ' ')'" >&2
else
  read -r feed lottery_age lottery_stopped < "$work/lottery"
  case "$feed $lottery_stopped" in
    off*) echo "backup-age: the lottery's job is switched off" ;;
    *0) echo "backup-age: no whole read of the lottery's jackpots for $lottery_age hours" ;;
    *) echo "backup-age: the lottery's job has STOPPED itself; no whole read of its jackpots for $lottery_age hours" ;;
  esac
fi

# The certificates the front door serves (ADR 0014): certificate_left_ratio,
# the share of its lifetime a certificate has left, 1 when new and 0 when
# expired, for the worst of the three names. A share, not days: Caddy renews
# at a third left, and Let's Encrypt is shortening its lifetimes. It asks the
# proxy on this VM by each name, as a browser would: a TLS handshake, checked
# against the VM's trusted CAs, and no request after it. So it sees what a
# visitor gets, never a file the proxy hasn't loaded.
# - A certificate a visitor can't or shouldn't get: 0, so the alarm fires.
#   Expired, not valid for its name, from a CA the VM doesn't trust, or from
#   any but Let's Encrypt; or the proxy answers and has none for the name.
# - A name that can't be asked, the proxy not answering or hanging up: nothing,
#   saying why, even with the others healthy, since they'd hide it. So a
#   deploy's restart never fires the alarm, and certificate_silent, an absence
#   alarm, covers a proxy that stays so. Unless another name's is 0: that is
#   the worst, whatever this one's.
# PROXY_ADDR replaces the proxy's address, for tests.
cert_left=""
site="$(sed -n 's/^SITE_HOST=//p' "$SETTINGS_FILE" | tail -1)"
auth="$(sed -n 's/^AUTH_HOST=//p' "$SETTINGS_FILE" | tail -1)"
if [ -z "$site" ] || [ -z "$auth" ]; then
  echo "backup-age: no SITE_HOST or AUTH_HOST in $SETTINGS_FILE, so no certificate to ask for" >&2
# At most 30 s, so a proxy that hangs can't hold up the backup's age.
elif ! timeout 30 python3 -I - "${PROXY_ADDR:-127.0.0.1:443}" "$site" "www.$site" "$auth" > "$work/certificates" <<'PY'
import socket, ssl, sys, time
host, port = sys.argv[1].rsplit(":", 1)
lefts = []
for name in sys.argv[2:]:
    try:
        with socket.create_connection((host, int(port)), timeout=5) as s, \
                ssl.create_default_context().wrap_socket(s, server_hostname=name) as tls:
            cert = tls.getpeercert()
        start, end = (ssl.cert_time_to_seconds(cert[k]) for k in ("notBefore", "notAfter"))
        issuer = dict(pair for part in cert["issuer"] for pair in part).get("organizationName")
        left = (end - time.time()) / (end - start)
        said = f"{left:.3f} of its lifetime left, until {cert['notAfter']}"
        if issuer != "Let's Encrypt":
            left, said = 0, f"from '{issuer}', not Let's Encrypt"
    # An OSError too, so first. A hang-up mid-handshake isn't an answer.
    except ssl.SSLError as e:
        left, said = (None, f"can't ask: {e}") if isinstance(e, ssl.SSLEOFError) else (0, f"none a visitor accepts: {e}")
    except OSError as e:
        left, said = None, f"can't ask: {e}"
    print(f"backup-age: {name}'s certificate: {said}", file=sys.stderr)
    lefts.append(left)
if None not in lefts or 0 in lefts:
    print(f"{min(x for x in lefts if x is not None):.3f}")
PY
then
  echo "backup-age: the certificates' check failed or took over 30 s" >&2
else
  cert_left="$(cat "$work/certificates")"
  echo "backup-age: the worst certificate the front door serves has ${cert_left:-?} of its lifetime left"
fi

# The keep-alive's age, in hours (ADR 0001, #90): since its last pass
# (keepalive.sh writes STATE_DIR/keepalive-passed), or, before the first,
# since it was installed (STATE_DIR/keepalive-installed). Posted hourly
# here, so its alarm needs no absence alarm of its own for a daily job.
keepalive_age=""
if [ -n "${STATE_DIR:-}" ]; then
  since="$(cat "$STATE_DIR/keepalive-passed" 2>/dev/null || cat "$STATE_DIR/keepalive-installed" 2>/dev/null || true)"
  case "$since" in
    ''|*[!0-9]*) ;;
    *) keepalive_age="$(( ($(date -u +%s) - since) / 3600 ))"
       echo "backup-age: the last passing keep-alive was $keepalive_age hours ago" ;;
  esac
fi

# Each value to post, by name; one left empty above isn't posted.
for m in "backup_age_hours $age" "drill_age_days $drill_age" "drill_last_ok $drill_last" "keycloak_indexes_ok $indexes_ok" \
    "keepalive_age_hours $keepalive_age" "keycloak_heap_live_ratio $heap_ratio" \
    "keycloak_anon_ratio $anon_ratio" "oom_kills $oom_kills" "keycloak_restarts $restarts" \
    "keycloak_gc_pause_seconds $gc_pause" "keycloak_full_gcs $full_gcs" \
    "quakes_age_hours $quakes_age" "quakes_invalid_runs $quakes_invalid" \
    "lottery_age_hours $lottery_age" "lottery_stopped $lottery_stopped" \
    "certificate_left_ratio $cert_left"; do
  case "$m" in *' ') ;; *) echo "$m" >> "$work/post" ;; esac
done
if [ -n "${HEARTBEAT_FILE:-}" ]; then
  cat "$work/post" >> "$HEARTBEAT_FILE"
  exit 0
fi
: "${COMPARTMENT_ID:?set COMPARTMENT_ID}"
now="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
data="$(while read -r name value; do
  printf '{"namespace": "namuroh", "compartmentId": "%s", "name": "%s", "dimensions": {"source": "backup-check"}, "datapoints": [{"timestamp": "%s", "value": %s}]}\n' "$COMPARTMENT_ID" "$name" "$now" "$value"
done < "$work/post" | paste -sd, -)"
oci monitoring metric-data post --auth instance_principal \
  --endpoint "https://telemetry-ingestion.${OCI_REGION:?set OCI_REGION}.oraclecloud.com" \
  --metric-data "[$data]" >/dev/null
