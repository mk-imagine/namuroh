# The restore drill (ADR 0009, the drill, scripted; #51): monthly, production's
# VM creates an Always Free database in a compartment of its own, restores the
# newest nightly backup into it, checks it, and deletes it
# (deploy/deployer/drill.sh).

# Beside namuroh, not inside it, so none of namuroh's grants reach it.
resource "oci_identity_compartment" "drill" {
  compartment_id = var.compartment_ocid
  name           = "namuroh-drill"
  description    = "namuroh: the restore drill's database, created and deleted by each drill (ADR 0009)"
  enable_delete  = true
}

# One Always Free database, and nothing that costs money: every paid
# Autonomous Database size zeroed. Quota statements apply in order, so the
# zero comes first and the set after it (Oracle's quota syntax).
resource "oci_limits_quota" "drill" {
  compartment_id = var.compartment_ocid
  name           = "namuroh-drill"
  description    = "The restore drill: one Always Free database, nothing paid (ADR 0009)"
  statements = [
    "zero database quotas in compartment ${oci_identity_compartment.drill.name}",
    "set database quota adb-free-count to 1 in compartment ${oci_identity_compartment.drill.name}",
  ]
}

# The VM's only grant for the drill: databases in namuroh-drill, and nowhere
# else; production's database stays out of its reach.
resource "oci_identity_policy" "vm_drill" {
  compartment_id = oci_identity_compartment.drill.id
  name           = "namuroh-vm-drill"
  description    = "The VM creates and deletes the restore drill's database (ADR 0009)"
  statements = [
    "Allow ${local.vm_group} to manage autonomous-databases in compartment id ${oci_identity_compartment.drill.id}",
  ]
}

# Any database in namuroh-drill reads the backups, so each drill's new one
# can at once, with no group made per drill: inspect and read only.
resource "oci_identity_dynamic_group" "drill_db" {
  compartment_id = var.tenancy_ocid
  name           = "namuroh-drill-db"
  description    = "The restore drill's database: any Autonomous Database in namuroh-drill"
  matching_rule  = "ALL {resource.type = 'autonomousdatabase', resource.compartment.id = '${oci_identity_compartment.drill.id}'}"
}

resource "oci_identity_policy" "drill_db" {
  compartment_id = oci_identity_compartment.namuroh.id
  name           = "namuroh-drill-db-backups"
  description    = "The restore drill's database reads the backups (ADR 0009)"
  statements = [
    "Allow dynamic-group '${var.identity_domain}'/'${oci_identity_dynamic_group.drill_db.name}' to {OBJECT_INSPECT, OBJECT_READ} in ${local.compartment} where target.bucket.name = '${oci_objectstorage_bucket.backups.name}'",
  ]
}

# A failed drill, until one passes: drill_last_ok 0, the last drill's result
# (deploy/deployer/drill.sh), which the backups' hourly check
# (deploy/deployer/backup-age.sh) posts from the data volume, so the alarm
# stays firing until a drill passes. drill_ok, the drill's own single post,
# emptied this alarm's window an hour later, and so cleared it with the
# drill still failing (2026-12-18). Two hours, so a late hourly check never
# leaves the interval empty; it fires at the first check after the failure,
# and clears within two hours of a pass.
resource "oci_monitoring_alarm" "drill_failed" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: the restore drill failed"
  namespace             = "namuroh"
  query                 = "drill_last_ok[2h]{source = \"backup-check\"}.min() < 1"
  pending_duration      = "PT1M"
  severity              = "CRITICAL"
  body                  = "The last restore drill failed: the newest backup didn't restore and check out (ADR 0009). This stays firing until a drill passes. See why over WireGuard: sudo journalctl -u namuroh-drill -n 200. Run it again: sudo systemctl start namuroh-drill."
  message_format        = "ONS_OPTIMIZED"
  destinations          = [oci_ons_notification_topic.alerts.id]
  is_enabled            = true
}

# No passing drill in 35 days: drill_age_days, posted hourly by the backups'
# check (deploy/deployer/backup-age.sh), whose own absence alarm covers it.
resource "oci_monitoring_alarm" "drill_stale" {
  compartment_id        = oci_identity_compartment.namuroh.id
  metric_compartment_id = oci_identity_compartment.namuroh.id
  display_name          = "namuroh: no passing restore drill in 35 days"
  namespace             = "namuroh"
  # Two hours, so a late hourly check never leaves the interval empty.
  query            = "drill_age_days[2h]{source = \"backup-check\"}.max() > 35"
  pending_duration = "PT5M"
  severity         = "CRITICAL"
  body             = "No restore drill has passed in 35 days: the monthly drill failed or didn't run, or the data volume isn't mounted at /data, where the drill's times are kept (ADR 0009). Over WireGuard: systemctl list-timers namuroh-drill.timer; sudo journalctl -u namuroh-drill -n 200; sudo journalctl -u namuroh-backup-check -n 20; mountpoint /data."
  message_format   = "ONS_OPTIMIZED"
  destinations     = [oci_ons_notification_topic.alerts.id]
  is_enabled       = true
}
