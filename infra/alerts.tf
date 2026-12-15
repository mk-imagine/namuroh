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
