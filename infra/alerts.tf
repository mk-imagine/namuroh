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
