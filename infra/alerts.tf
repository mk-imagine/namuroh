# One alert channel (ADR 0015): the topic namuroh-alerts, emailing two
# addresses. It replaces the topic and budget set up in the console.
resource "oci_ons_notification_topic" "alerts" {
  compartment_id = oci_identity_compartment.namuroh.id
  name           = "namuroh-alerts"
  description    = "Every production alert (ADR 0015)"
}

resource "oci_ons_subscription" "email" {
  for_each       = toset(var.alert_emails)
  compartment_id = oci_identity_compartment.namuroh.id
  topic_id       = oci_ons_notification_topic.alerts.id
  protocol       = "EMAIL"
  endpoint       = each.value
}

# Oracle's four Always Free warnings (ADR 0001): a stop and a termination,
# each with its reminder 48 hours before.
resource "oci_events_rule" "free_db_warnings" {
  compartment_id = oci_identity_compartment.namuroh.id
  display_name   = "namuroh-free-db-warnings"
  description    = "Always Free database stop and termination warnings (ADR 0001)"
  is_enabled     = true
  condition = jsonencode({
    eventType = [
      "com.oraclecloud.databaseservice.freeautonomousdatabasestopreminder",
      "com.oraclecloud.databaseservice.freeautonomousdatabasestopped",
      "com.oraclecloud.databaseservice.freeautonomousdatabaseterminationreminder",
      "com.oraclecloud.databaseservice.freeautonomousdatabaseterminated",
    ]
  })

  actions {
    actions {
      action_type = "ONS"
      is_enabled  = true
      topic_id    = oci_ons_notification_topic.alerts.id
      description = "To namuroh-alerts"
    }
  }
}

# A $1 monthly budget on the whole tenancy, so any charge shows at once. Budget
# alerts are email only (ADR 0015), to the same addresses.
resource "oci_budget_budget" "tenancy" {
  count          = length(var.alert_emails) == 0 ? 0 : 1
  compartment_id = var.tenancy_ocid
  target_type    = "COMPARTMENT"
  targets        = [var.tenancy_ocid]
  amount         = 1
  reset_period   = "MONTHLY"
  display_name   = "namuroh-any-spend"
  description    = "Alerts on any spend in the namuroh tenancy"
}

resource "oci_budget_alert_rule" "actual" {
  count          = length(oci_budget_budget.tenancy)
  budget_id      = oci_budget_budget.tenancy[0].id
  display_name   = "actual-spend"
  type           = "ACTUAL"
  threshold      = 1 # percent of $1, so about $0.01
  threshold_type = "PERCENTAGE"
  recipients     = join(",", var.alert_emails)
  message        = "namuroh: the tenancy has started incurring charges."
}

resource "oci_budget_alert_rule" "forecast" {
  count          = length(oci_budget_budget.tenancy)
  budget_id      = oci_budget_budget.tenancy[0].id
  display_name   = "forecast-spend"
  type           = "FORECAST"
  threshold      = 100
  threshold_type = "PERCENTAGE"
  recipients     = join(",", var.alert_emails)
  message        = "namuroh: the tenancy is forecast to spend at least $1 this month."
}

# The deployer's heartbeat (ADR 0015, #92): deploy_ok, posted after every run,
# 1 when it ended well and 0 when it failed (deploy/deployer/deployer.sh).
resource "oci_monitoring_alarm" "deploys_failing" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: deploys are failing"
  namespace             = "namuroh"
  # No run ended well for 15 minutes: three runs in a row. One failure that
  # the next run fixes never fires.
  query            = "deploy_ok[5m]{source = \"deployer\"}.max() < 1"
  pending_duration = "PT15M"
  severity         = "CRITICAL"
  body             = "Every run of the deployer on production's VM has failed for 15 minutes. Production keeps running the release it had. See why on the VM: sudo journalctl -u namuroh-deployer -n 100 (deploy/README.md)."
  message_format   = "ONS_OPTIMIZED"
  destinations     = [oci_ons_notification_topic.alerts.id]
  is_enabled       = true
}

resource "oci_monitoring_alarm" "deployer_silent" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: the deployer stopped reporting"
  namespace             = "namuroh"
  # It runs every five minutes; a deploy can take up to 45. No heartbeat for
  # an hour means the VM, Docker or the deployer's timer is down.
  # absent() is 1 while the interval holds no point, so the interval spans
  # two of the deployer's 5-minute runs, and the silence must last an hour
  # (pending_duration's most) before it fires. absent(3d) keeps tracking a
  # stream that went quiet for 3 days, so a dead VM stays firing.
  query            = "deploy_ok[10m]{source = \"deployer\"}.groupBy(source).absent(3d)"
  pending_duration = "PT1H"
  severity         = "CRITICAL"
  body             = "No heartbeat from production's deployer for over an hour: the VM may be down, or its timer stopped. Check the VM in the console, then over WireGuard: systemctl status namuroh-deployer.timer docker."
  message_format   = "ONS_OPTIMIZED"
  destinations     = [oci_ons_notification_topic.alerts.id]
  is_enabled       = true
}

# Keycloak down (#175): keycloak_up, posted by every run of the deployer with
# deploy_ok (deploy/deployer/deployer.sh), 1 while Keycloak runs and its
# latest healthcheck (/health/ready) passed, else 0. A run holds the deploy
# lock, so a deploy's owner run, which stops Keycloak on purpose, is never
# seen; a pass that finds the lock taken posts nothing. The same post as
# deploy_ok, so deployer_silent covers it going silent.
resource "oci_monitoring_alarm" "keycloak_down" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: Keycloak is down"
  namespace             = "namuroh"
  # Runs come about 6 minutes apart, so 10 minutes always holds one or two,
  # and all of them must be 0. Pending 5 minutes, so a lone 0 between two
  # 1s (Docker's restart of a crashed Keycloak) never fires: its window
  # holds no 1 for about 2 minutes. A Keycloak that stays down fires 9 to 16
  # minutes after it stopped.
  query            = "keycloak_up[10m]{source = \"deployer\"}.max() < 1"
  pending_duration = "PT5M"
  severity         = "CRITICAL"
  body             = "Production's Keycloak has been stopped, or failing its readiness check (/health/ready), for every deployer run in over 10 minutes: nobody can sign in. Each run starts a stopped Keycloak again, so either that failed or Keycloak runs but isn't ready. Over WireGuard: sudo docker ps -a --filter name=keycloak; sudo journalctl -u namuroh-deployer -n 50 (says why); sudo docker logs --since 30m namuroh-keycloak-1 2>&1 | tail -50."
  message_format   = "ONS_OPTIMIZED"
  destinations     = [oci_ons_notification_topic.alerts.id]
  is_enabled       = true
}

# The deployer's own files (#233): deployer_files_ok, posted with deploy_ok
# by every run from /opt/namuroh (deploy/deployer/deployer.sh), 1 when the
# installed files are the version the running record carries, else 0. A
# deploy installs them from the record, so a 0 that lasts means one wasn't:
# its files were refused, launch.sh fell back from a version that failed,
# send-deployer.sh sent another commit's, or the record predates #233. The
# same post as deploy_ok, so deployer_silent covers it going silent; a VM
# still on the layout before #233 posts none, and never fires it.
resource "oci_monitoring_alarm" "deployer_files_stale" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: the deployer's files aren't the running release's"
  namespace             = "namuroh"
  # Every run for an hour: the deploy that installs them posts 1 at once.
  query            = "deployer_files_ok[1h]{source = \"deployer\"}.max() < 1"
  pending_duration = "PT5M"
  severity         = "CRITICAL"
  body             = "For an hour, the deployer's own files on production's VM (deployer.sh, the drill, the backups' check, the keep-alive, their units) haven't been the ones the running release carries, so the next drill may not understand the schema it restores. Over WireGuard: sudo journalctl -u namuroh-deployer -n 100 (says why); cat /var/lib/namuroh-deployer/self/bad. See deploy/README.md, \"The deployer's own files\"."
  message_format   = "ONS_OPTIMIZED"
  destinations     = [oci_ons_notification_topic.alerts.id]
  is_enabled       = true
}

# The backups' outside check (ADR 0009, #50): backup_age_hours, the newest
# dump's age, posted hourly from the VM (deploy/deployer/backup-age.sh).
resource "oci_monitoring_alarm" "backups_stale" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: no recent backup"
  namespace             = "namuroh"
  # The job runs at 3:30 am Pacific and retries for 6 hours: past 30 hours,
  # a night's backup is missing (ADR 0010).
  # Two hours, so a late hourly check never leaves the interval empty.
  query            = "backup_age_hours[2h]{source = \"backup-check\"}.max() > 30"
  pending_duration = "PT5M"
  severity         = "CRITICAL"
  body             = "The newest backup in namuroh-backups is over 30 hours old: last night's didn't happen. See why in the database: select * from db_backup.backup_log order by started desc (ADR 0009)."
  message_format   = "ONS_OPTIMIZED"
  destinations     = [oci_ons_notification_topic.alerts.id]
  is_enabled       = true
}

resource "oci_monitoring_alarm" "backup_check_silent" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: the backup check stopped reporting"
  namespace             = "namuroh"
  # Hourly; three missed hours means the check, or the VM, is down.
  # As deployer_silent: the interval spans two hourly checks, and the
  # silence must last another hour, so it fires about 3 hours after the last.
  query            = "backup_age_hours[2h]{source = \"backup-check\"}.groupBy(source).absent(3d)"
  pending_duration = "PT1H"
  severity         = "CRITICAL"
  body             = "No backup age from production's VM for 3 hours: its hourly check stopped. Over WireGuard: systemctl status namuroh-backup-check.timer."
  message_format   = "ONS_OPTIMIZED"
  destinations     = [oci_ons_notification_topic.alerts.id]
  is_enabled       = true
}

# Keycloak's index check (ADR 0004, #142): keycloak_indexes_ok, posted hourly
# by the backups' check (deploy/deployer/backup-age.sh), 0 when the running
# Keycloak's log since its start reports a missing or invalid index, or a
# check that couldn't run. The backups' check's absence alarm covers it going
# silent; no running Keycloak posts nothing, so none here.
resource "oci_monitoring_alarm" "keycloak_indexes" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: Keycloak's index check failed"
  namespace             = "namuroh"
  # A 0 sticks until Keycloak starts again, so it repeats hourly; one is
  # enough. Two hours, so a late hourly check never leaves the interval empty.
  query            = "keycloak_indexes_ok[2h]{source = \"backup-check\"}.min() < 1"
  pending_duration = "PT5M"
  severity         = "CRITICAL"
  body             = "Production's Keycloak reports a missing or invalid database index, or couldn't check for them (ADR 0004). Over WireGuard: sudo docker logs namuroh-keycloak-1 2>&1 | grep 'database index'. Add a missing index through a migration or Keycloak's own upgrade, never by hand. The check runs again each time Keycloak starts."
  message_format   = "ONS_OPTIMIZED"
  destinations     = [oci_ons_notification_topic.alerts.id]
  is_enabled       = true
}

# Keycloak's memory (ADR 0004, #24), posted hourly by the backups' check
# (deploy/deployer/backup-age.sh) while Keycloak runs. ADR 0004 measured,
# with the heap capped at 512 MiB and a 1400 MiB limit: a container peak of
# 687-757 MiB, a retained heap of 96-165 MiB, and about 920 MiB at worst.
# The counts are each hour's increase, so their alarms clear an hour or two
# after one, and the next one emails again.

# Retained heap above 80% of the cap (410 MiB), about 2.5 times the most
# measured: what's left for new objects is too little, so full GCs and then
# an exit on OutOfMemoryError come next. It moves slowly, so an hourly value
# is enough; one is enough to fire.
resource "oci_monitoring_alarm" "keycloak_heap_high" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: Keycloak's retained heap is near its cap"
  namespace             = "namuroh"
  # Two hours, so a late hourly check never leaves the interval empty.
  query            = "keycloak_heap_live_ratio[2h]{source = \"backup-check\"}.max() > 0.8"
  pending_duration = "PT5M"
  severity         = "CRITICAL"
  body             = "Production's Keycloak keeps over 80% of its 512 MiB heap after collections; ADR 0004 measured at most 165 MiB. Sessions, the users cache or stored events may be growing. Over WireGuard: sudo docker exec namuroh-keycloak-1 jcmd 1 GC.class_histogram | head -30. A larger heap (JAVA_OPTS_KC_HEAP) needs the container limit raised by as much (ADR 0004)."
  message_format   = "ONS_OPTIMIZED"
  destinations     = [oci_ons_notification_topic.alerts.id]
  is_enabled       = true
}

# Anonymous memory above 85% of the limit (1190 of 1400 MiB): 270 MiB past
# ADR 0004's worst case, so memory outside the heap is growing beyond what
# was measured, with 210 MiB left before the OOM killer.
resource "oci_monitoring_alarm" "keycloak_anon_high" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: Keycloak's memory is near its limit"
  namespace             = "namuroh"
  query                 = "keycloak_anon_ratio[2h]{source = \"backup-check\"}.max() > 0.85"
  pending_duration      = "PT5M"
  severity              = "CRITICAL"
  body                  = "Production's Keycloak uses over 85% of its 1400 MiB container limit in anonymous memory; ADR 0004's worst case is about 920 MiB. Past the limit, the kernel kills it. Over WireGuard: sudo docker stats --no-stream namuroh-keycloak-1. See ADR 0004, \"Memory is bounded by configuration\"."
  message_format        = "ONS_OPTIMIZED"
  destinations          = [oci_ons_notification_topic.alerts.id]
  is_enabled            = true
}

# Any OOM kill in the hour, in the cgroup above Keycloak's, which holds every
# container and the host's services: none happened in any measured run.
resource "oci_monitoring_alarm" "oom_kills" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: the kernel killed a process for memory"
  namespace             = "namuroh"
  query                 = "oom_kills[2h]{source = \"backup-check\"}.max() > 0"
  pending_duration      = "PT5M"
  severity              = "CRITICAL"
  body                  = "The kernel's OOM killer ended a process on production's VM in the last hour: a container over its memory limit, most likely. See which over WireGuard: sudo journalctl -k --since -2h | grep -iE 'oom-kill|killed process' (task= names it, task_memcg= its container's ID). If it was Keycloak, see ADR 0004, \"Memory is bounded by configuration\"."
  message_format        = "ONS_OPTIMIZED"
  destinations          = [oci_ons_notification_topic.alerts.id]
  is_enabled            = true
}

# Any restart of Keycloak by Docker in the hour: it exited on its own, from
# an OOM kill, an exit on OutOfMemoryError (-XX:+ExitOnOutOfMemoryError), or
# a crash. A deploy's stop and start isn't one.
resource "oci_monitoring_alarm" "keycloak_restarts" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: Keycloak exited and restarted"
  namespace             = "namuroh"
  query                 = "keycloak_restarts[2h]{source = \"backup-check\"}.max() > 0"
  pending_duration      = "PT5M"
  severity              = "CRITICAL"
  body                  = "Production's Keycloak exited on its own in the last hour, and Docker restarted it; sign-ins failed meanwhile. An OOM kill sends its own alarm too. Over WireGuard: sudo docker inspect namuroh-keycloak-1 | grep -E '\"(RestartCount|StartedAt)\"'; sudo docker logs --since 2h namuroh-keycloak-1 2>&1 | grep -iE 'OutOfMemoryError|ERROR' | tail."
  message_format        = "ONS_OPTIMIZED"
  destinations          = [oci_ons_notification_topic.alerts.id]
  is_enabled            = true
}

# Any full GC in the hour: G1 runs one only when it can't make room
# otherwise, and it stops everything for the whole heap: a forced one with
# 110 MiB retained took 171 ms (#24's spike), and more retained takes longer.
# None ran in any measured run, sign-ins at Keycloak's ceiling included.
# Those an operator asks for (jcmd, System.gc()) aren't counted.
# Micrometer's maximum pause covers only the last few minutes, gone by the
# hourly check, so this stands in for it.
resource "oci_monitoring_alarm" "keycloak_full_gcs" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: Keycloak ran a full GC"
  namespace             = "namuroh"
  query                 = "keycloak_full_gcs[2h]{source = \"backup-check\"}.max() > 0"
  pending_duration      = "PT5M"
  severity              = "CRITICAL"
  body                  = "Production's Keycloak stopped for a full garbage collection in the last hour: its heap ran out of room. Sign-ins stall for its length. Expect the retained-heap alarm next if it repeats. See ADR 0004, \"Memory is bounded by configuration\"."
  message_format        = "ONS_OPTIMIZED"
  destinations          = [oci_ons_notification_topic.alerts.id]
  is_enabled            = true
}

# Over 60 s paused for GC in an hour (1.7%). A minute of sign-ins at Keycloak's
# ceiling, about 47 a second, paused it 0.22 s (#24's spike), so a whole hour
# of them about 13 s: past 60, the collector, not the load, is the cause.
resource "oci_monitoring_alarm" "keycloak_gc_pauses" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: Keycloak spends long in GC pauses"
  namespace             = "namuroh"
  query                 = "keycloak_gc_pause_seconds[2h]{source = \"backup-check\"}.max() > 60"
  pending_duration      = "PT5M"
  severity              = "CRITICAL"
  body                  = "Production's Keycloak was paused for GC over 60 s in the last hour; even an hour of sign-ins at its ceiling pauses it about 13 s. The heap is likely too full: see the retained-heap alarm, and ADR 0004, \"Memory is bounded by configuration\"."
  message_format        = "ONS_OPTIMIZED"
  destinations          = [oci_ons_notification_topic.alerts.id]
  is_enabled            = true
}

# Keycloak's memory values stop without the backups' check stopping when
# Keycloak isn't running or its metrics can't be read, so an absence alarm of
# their own, as backup_check_silent's: about 3 hours after the last.
resource "oci_monitoring_alarm" "keycloak_memory_silent" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: Keycloak's memory stopped reporting"
  namespace             = "namuroh"
  query                 = "keycloak_heap_live_ratio[2h]{source = \"backup-check\"}.groupBy(source).absent(3d)"
  pending_duration      = "PT1H"
  severity              = "CRITICAL"
  body                  = "No Keycloak memory value from production's VM for 3 hours: Keycloak isn't running, or its metrics can't be read. Over WireGuard: sudo docker ps -a --filter name=keycloak; sudo journalctl -u namuroh-backup-check -n 20 says which value it can't read."
  message_format        = "ONS_OPTIMIZED"
  destinations          = [oci_ons_notification_topic.alerts.id]
  is_enabled            = true
}

# Quake watch's data (ADR 0021, "Alarms on staleness"): its job fetches
# USGS's feed every 15 minutes. The backups' check asks the running quakes
# service hourly (deploy/deployer/backup-age.sh) and posts quakes_age_hours,
# the hours since the data was last confirmed current, and
# quakes_invalid_runs, its runs in a row whose body failed validation. A
# service not running, or not able to say yet (just restarted), posts
# neither, so a deploy never fires these; quakes_silent covers it staying so.
# Two hours, so a late hourly check never leaves the interval empty; it also
# keeps a value above the threshold in the interval for up to 2 hours, so
# each alarm clears 1 to 2 hours after the fix's first good post.

# Older than 2 hours: about 8 runs in a row that fetched nothing current. The
# age crosses 2 hours 2 hours after the last good run, and the next hourly
# post shows it, so it fires 2 to 3 hours after the last good run (plus the
# 5 minutes pending): never on one or two failed runs.
resource "oci_monitoring_alarm" "quakes_stale" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: quake watch's data is stale"
  namespace             = "namuroh"
  query                 = "quakes_age_hours[2h]{source = \"backup-check\"}.max() > 2"
  pending_duration      = "PT5M"
  severity              = "CRITICAL"
  body                  = "Quake watch's data is over 2 hours old (ADR 0021): USGS is down, slow or refusing us, or the service's fetch job stopped. Pages still work and show the time the data is as of. Over WireGuard: sudo docker logs namuroh-quakes-1 2>&1 | grep -E 'fetch|feed' | tail. As ADMIN: select * from svc_quakes.feed_state."
  message_format        = "ONS_OPTIMIZED"
  destinations          = [oci_ons_notification_topic.alerts.id]
  is_enabled            = true
}

# 3 failed validations in a row (more than 2), 30 minutes of runs: USGS's
# body, fetched, isn't the shape we expect, and nothing is written meanwhile.
# One bad body that the next run replaces never fires. It fires at the first
# hourly post after the third, 35 to 95 minutes after the first bad body,
# pending included: before the stale alarm does.
resource "oci_monitoring_alarm" "quakes_invalid" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: USGS's feed fails validation"
  namespace             = "namuroh"
  query                 = "quakes_invalid_runs[2h]{source = \"backup-check\"}.max() > 2"
  pending_duration      = "PT5M"
  severity              = "CRITICAL"
  body                  = "Quake watch's last 3 or more fetches of USGS's feed failed validation (ADR 0021): USGS likely changed its format. Nothing is written until the service is fixed, so the data grows stale and the stale alarm follows. As ADMIN, see why: select last_error from svc_quakes.feed_state. Over WireGuard: sudo docker logs namuroh-quakes-1 2>&1 | grep -E 'fetch|feed' | tail."
  message_format        = "ONS_OPTIMIZED"
  destinations          = [oci_ons_notification_topic.alerts.id]
  is_enabled            = true
}

# quakes' values stop without the backups' check stopping when the service
# isn't running or doesn't answer, so an absence alarm of their own, as
# keycloak_memory_silent's: about 3 hours after the last. A deploy's restart
# misses an hour at most, which never fires it. absent(3d) tracks a stream
# that has posted before; one that never has (before the first deploy, or a
# first deploy whose service never answers) isn't shown to fire by anything
# we've tested, so after the first deploy, check in Metrics Explorer that
# quakes_age_hours has points (infra/README.md).
resource "oci_monitoring_alarm" "quakes_silent" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: quake watch stopped reporting"
  namespace             = "namuroh"
  query                 = "quakes_age_hours[2h]{source = \"backup-check\"}.groupBy(source).absent(3d)"
  pending_duration      = "PT1H"
  severity              = "CRITICAL"
  body                  = "No quake watch data age from production's VM for 3 hours: the quakes service is down, or its loopback listener doesn't answer feed-status, so the stale and invalid alarms can't fire. Over WireGuard: sudo docker ps -a --filter name=quakes; sudo journalctl -u namuroh-backup-check -n 20 says why it posted none."
  message_format        = "ONS_OPTIMIZED"
  destinations          = [oci_ons_notification_topic.alerts.id]
  is_enabled            = true
}

# The lottery's current jackpots (ADR 0025, section 6): a job in the service
# reads them once a day, behind a switch. The backups' check asks the running
# service hourly (deploy/deployer/backup-age.sh) and posts lottery_age_hours,
# the hours since a run last read every game's jackpot, and lottery_stopped,
# 1 once the job has stopped itself. With the switch off both are 0, so only
# lottery_silent watches. A service not running, or not able to say yet,
# posts neither, so a deploy never fires these. Two hours, as quake watch's:
# each alarm clears 1 to 2 hours after the first good post.

# Older than 36 hours (ADR 0021's limit). A good run a day keeps the age
# under about 24.5, so one daily run that fails, or finds a jackpot not in
# yet, fires it about 12 hours later, well before the next one.
resource "oci_monitoring_alarm" "lottery_stale" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: the lottery's jackpots are stale"
  namespace             = "namuroh"
  query                 = "lottery_age_hours[2h]{source = \"backup-check\"}.max() > 36"
  pending_duration      = "PT5M"
  severity              = "CRITICAL"
  body                  = "The lottery calculator's daily job hasn't read every game's current jackpot for over 36 hours (ADR 0025): its source is down or slow, a jackpot isn't in yet, or the job has stopped itself, which sends its own alarm. The last good jackpots still show, with when they were read. Over WireGuard: sudo docker logs namuroh-lottery-1 2>&1 | grep -E 'feed|fetch|jackpot' | tail. It asks again by itself at 10:00 UTC. See deploy/README.md, \"The current jackpots\"."
  message_format        = "ONS_OPTIMIZED"
  destinations          = [oci_ons_notification_topic.alerts.id]
  is_enabled            = true
}

# Stopped at all: the job stops at its first refusal, block or answer it
# can't trust, and stays so until a person clears it, so one value is enough.
resource "oci_monitoring_alarm" "lottery_stopped" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: the lottery's job has stopped itself"
  namespace             = "namuroh"
  query                 = "lottery_stopped[2h]{source = \"backup-check\"}.max() > 0"
  pending_duration      = "PT5M"
  severity              = "CRITICAL"
  body                  = "The lottery calculator's daily job was refused or blocked by its source, or got an answer it can't trust, and asks nothing more until a person clears it (ADR 0025). The last good jackpots still show. First read why, over WireGuard: sudo docker logs namuroh-lottery-1 2>&1 | grep 'the feed is stopped' | tail -1. If it's a refusal (status 403 or 429, or a page in the JSON's place), leave it stopped. Never clear it to quiet this alarm. See deploy/README.md, \"The current jackpots\"."
  message_format        = "ONS_OPTIMIZED"
  destinations          = [oci_ons_notification_topic.alerts.id]
  is_enabled            = true
}

# An absence alarm of its own, as quakes_silent's, about 3 hours after the
# last value, with the switch on or off. As there, absent() isn't shown to
# fire for a metric never posted, so check in Metrics Explorer that it has
# points before the switch is first on.
resource "oci_monitoring_alarm" "lottery_silent" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: the lottery calculator stopped reporting"
  namespace             = "namuroh"
  query                 = "lottery_age_hours[2h]{source = \"backup-check\"}.groupBy(source).absent(3d)"
  pending_duration      = "PT1H"
  severity              = "CRITICAL"
  body                  = "No value from the lottery calculator for 3 hours: the service is down, or doesn't answer feed-status, so its stale and stopped alarms can't fire. Over WireGuard: sudo docker ps -a --filter name=lottery; sudo journalctl -u namuroh-backup-check -n 30 | grep lottery says why it posted none."
  message_format        = "ONS_OPTIMIZED"
  destinations          = [oci_ons_notification_topic.alerts.id]
  is_enabled            = true
}

# The certificates the front door serves (ADR 0014): certificate_left_ratio,
# posted hourly by the backups' check (deploy/deployer/backup-age.sh), the
# share of its lifetime left to the worst of the three names' certificates,
# and 0 for one a visitor can't or shouldn't get: expired, for another name,
# not from Let's Encrypt, or none at all.

# Below a quarter. Caddy renews at a third left, and Let's Encrypt's renewal
# window ends at 0.32, so a renewal that works never gets here. One that
# fails is tried again, up to 6 hours apart, until it does: 7.5 days of
# failures on a 90-day certificate, with 22 days left; 5 and 16 on a 64-day
# one (Let's Encrypt's from 2027-02-10); 3.75 and 11 on a 45-day one (from
# 2028-02-16). A share, so none of those dates changes it.
resource "oci_monitoring_alarm" "certificate_expiring" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: a certificate is close to expiry"
  namespace             = "namuroh"
  # Two hours, so a late hourly check never leaves the interval empty.
  query            = "certificate_left_ratio[2h]{source = \"backup-check\"}.min() < 0.25"
  pending_duration = "PT5M"
  severity         = "CRITICAL"
  body             = "A certificate production's front door serves has under a quarter of its lifetime left, so its renewals have failed for days; or, at 0, a visitor gets none that's valid. Browsers refuse the site once it expires. Which name, and why, over WireGuard: sudo journalctl -u namuroh-backup-check -n 30 | grep certificate. Why Caddy can't renew it: sudo docker logs --since 24h namuroh-proxy-1 2>&1 | grep '\"logger\":\"tls' | tail. Then deploy/README.md, \"The certificates\"."
  message_format   = "ONS_OPTIMIZED"
  destinations     = [oci_ons_notification_topic.alerts.id]
  is_enabled       = true
}

# The value stops without the backups' check stopping when the proxy doesn't
# answer for a name, so an absence alarm of its own, as quakes_silent's:
# about 3 hours after the last. A deploy's restart misses an hour at most.
# As there, absent() isn't shown to fire for a metric never posted, so check
# in Metrics Explorer that it has points before counting on either alarm.
resource "oci_monitoring_alarm" "certificate_silent" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: the certificates stopped reporting"
  namespace             = "namuroh"
  query                 = "certificate_left_ratio[2h]{source = \"backup-check\"}.groupBy(source).absent(3d)"
  pending_duration      = "PT1H"
  severity              = "CRITICAL"
  body                  = "No certificate value from production's VM for 3 hours: the front door doesn't answer on port 443 for at least one of its names, so the site is likely down, and the expiry alarm can't fire. Over WireGuard: sudo docker ps -a --filter name=proxy; sudo journalctl -u namuroh-backup-check -n 30 | grep certificate says which name and why."
  message_format        = "ONS_OPTIMIZED"
  destinations          = [oci_ons_notification_topic.alerts.id]
  is_enabled            = true
}

# The database's keep-alive (ADR 0001, #90): daily, production's VM signs in
# as keepalive and runs one query (deploy/deployer/keepalive.sh), posting
# keepalive_ok, 1 or 0. Always Free stops a database after 7 days without
# activity, so a failed run alerts at once, with days to spare.
resource "oci_monitoring_alarm" "keepalive_failed" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: the database keep-alive failed"
  namespace             = "namuroh"
  query                 = "keepalive_ok[1h]{source = \"keepalive\"}.min() < 1"
  pending_duration      = "PT1M"
  severity              = "CRITICAL"
  body                  = "Today's keep-alive couldn't sign in as keepalive and run its query, after retrying (ADR 0001). Always Free stops the database after 7 days without activity. See why over WireGuard: sudo journalctl -u namuroh-keepalive -n 100. Run it again: sudo systemctl start namuroh-keepalive."
  message_format        = "ONS_OPTIMIZED"
  destinations          = [oci_ons_notification_topic.alerts.id]
  is_enabled            = true
}

# No passing keep-alive in 50 hours: two daily runs missed or failed.
# keepalive_age_hours is posted hourly by the backups' check
# (deploy/deployer/backup-age.sh), whose own absence alarm covers it, so a
# daily job needs no absence alarm of its own (ADR 0015: an absence alarm's
# interval spans two posts, and a daily one's would be two days).
resource "oci_monitoring_alarm" "keepalive_stale" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: no passing keep-alive in 2 days"
  namespace             = "namuroh"
  # Two hours, so a late hourly check never leaves the interval empty.
  query            = "keepalive_age_hours[2h]{source = \"backup-check\"}.max() > 50"
  pending_duration = "PT5M"
  severity         = "CRITICAL"
  body             = "No keep-alive has passed in over 2 days: the daily run failed or didn't run (ADR 0001). Always Free stops the database after 7 days without activity. Over WireGuard: systemctl list-timers namuroh-keepalive.timer; sudo journalctl -u namuroh-keepalive -n 100."
  message_format   = "ONS_OPTIMIZED"
  destinations     = [oci_ons_notification_topic.alerts.id]
  is_enabled       = true
}

# Sessions running out (ADR 0010, #64): Always Free allows 30 at once, and at
# 30 a new connection is dropped without an Oracle error. Oracle's own metric
# Sessions (namespace oci_autonomous_database, every minute) counts them from
# the database's side, so it still reports when no new sign-in can get in;
# nothing on the VM posts it. Its absence alarm, below, also shows whether
# Oracle emits it for an Always Free database at all: the docs don't say.
resource "oci_monitoring_alarm" "sessions_high" {
  count                 = length(oci_database_autonomous_database.namuroh)
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: the database is running out of sessions"
  namespace             = "oci_autonomous_database"
  # More than 24 of the 30 leaves fewer than the 6 free the nightly backup
  # waits for, and little for a surge. Oracle's alarms on this namespace take
  # intervals of 5 minutes or more; 10 minutes of it, so the backup's 3
  # sessions for 85 s, or a short burst, never fire it alone.
  query            = "Sessions[5m]{resourceId = \"${oci_database_autonomous_database.namuroh[0].id}\"}.max() > 24"
  pending_duration = "PT10M"
  severity         = "CRITICAL"
  body             = "Production's database has held more than 24 of its 30 sessions for 10 minutes (ADR 0010). At 30 it drops new connections, services answer 503, and the nightly backup waits for 6 free. As ADMIN, see who holds them: select username, count(*) from v$session group by username order by 2 desc. A service over its cap or a pool that doesn't close its idle connections is the usual cause."
  message_format   = "ONS_OPTIMIZED"
  destinations     = [oci_ons_notification_topic.alerts.id]
  is_enabled       = true
}

resource "oci_monitoring_alarm" "sessions_silent" {
  count                 = length(oci_database_autonomous_database.namuroh)
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: the database's session count stopped reporting"
  namespace             = "oci_autonomous_database"
  # As deployer_silent (ADR 0015): the interval spans more than two of the
  # metric's points, and the silence must last an hour before it fires. A
  # stopped database is silent too; Oracle's own warnings say so first.
  query            = "Sessions[10m]{resourceId = \"${oci_database_autonomous_database.namuroh[0].id}\"}.groupBy(resourceId).absent(3d)"
  pending_duration = "PT1H"
  severity         = "CRITICAL"
  body             = "Oracle hasn't reported production's database's session count for over an hour, so the alarm for running out of sessions can't fire. Check that the database is Available in the console. If it is, see whether the metric Sessions in oci_autonomous_database has any points for it (Monitoring, Metrics Explorer)."
  message_format   = "ONS_OPTIMIZED"
  destinations     = [oci_ons_notification_topic.alerts.id]
  is_enabled       = true
}

# The database filling (20 GB on Always Free): Oracle's StorageUsed, in GB,
# hourly. Bytes, not StorageUtilization's percent, whose 100% is the reserved
# maximum: the API took 1 TB at creation and reads it back empty (README,
# "Checked at the first build"), so that percent's base is uncertain.
resource "oci_monitoring_alarm" "storage_high" {
  count                 = length(oci_database_autonomous_database.namuroh)
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: the database is over 80% full"
  namespace             = "oci_autonomous_database"
  # 16 GB is 80% of 20. Two hours, so a late hourly point never leaves the
  # interval empty.
  query            = "StorageUsed[2h]{resourceId = \"${oci_database_autonomous_database.namuroh[0].id}\"}.max() > 16"
  pending_duration = "PT5M"
  severity         = "CRITICAL"
  body             = "Production's database uses over 16 GB of Always Free's 20 GB. When it's full, writes fail. As ADMIN, see what takes the space: select owner, segment_name, round(sum(bytes)/1e9, 2) gb from dba_segments group by owner, segment_name order by 3 desc fetch first 20 rows only. Dropped tables in the recycle bin count too: select owner, count(*) from dba_recyclebin group by owner."
  message_format   = "ONS_OPTIMIZED"
  destinations     = [oci_ons_notification_topic.alerts.id]
  is_enabled       = true
}
