# Spike: the one alert channel (#80)

**Status:** Started 2026-12-12.
**Issue:** #80. Its answer is the channel for #50 (a missing backup), #64 (sessions running out), #24 (Keycloak's memory), ADR 0014's certificate expiry and ADR 0001's database warnings.

## The question

Every alert should go one way, so none is missed. The proposal: one OCI Notifications topic in the `namuroh` tenancy, `namuroh-alerts`, with an email subscription. Oracle's events reach it through Events rules. Everything we run reports a heartbeat to OCI Monitoring, and alarms on those heartbeats publish to the topic, both on a bad value and when the heartbeat stops (`absent()`).

What Oracle's docs say (read 2026-12-12):
- Always Free includes 1,000 notification emails and 1 million HTTPS notifications a month, and 500 million Monitoring data points ingested.
- Notifications delivers by email, HTTPS, Slack, PagerDuty, SMS or a function. An email subscription must be confirmed before it receives anything.
- MQL's `absent()` is true when a metric is missing for a whole interval; its detection period runs from 1 minute to 3 days, 2 hours by default.
- Custom metrics are posted with `PostMetricData`, to the `telemetry-ingestion` endpoint, in a namespace not starting with `oci_` or `oracle_`.
- Budget alerts are documented as email only. Events lists a budget event (`com.oraclecloud.budgets.createtriggeredalert`), without saying when it fires.

What this spike checks:

1. **A message published to the topic arrives by email,** and not in spam. From which address.
2. **An absence alarm on a custom metric fires,** and its message arrives through the topic, then it clears when the metric comes back. How long each takes.
3. **The alarm's message says what's wrong** clearly enough to act on.

## Pass

1 and 2 pass: then the topic is the channel, and heartbeats with absence alarms are how our own checks report. 3 is recorded, for writing alarm messages.

## Steps

1. In the `namuroh` console (sign-in through KeePassXC): create the topic `namuroh-alerts` and an email subscription; confirm it from the email.
2. Publish a test message from the console.
3. From Cloud Shell, post one data point of a test metric (namespace `namuroh_spike`, metric `heartbeat`). Create an alarm on `heartbeat[1m].absent(5m)`, or the console's equivalent, publishing to the topic. Wait for it to fire; post again; wait for it to clear.
4. Delete the test alarm. Keep the topic and the subscription as the real channel; Terraform takes them over later (#89).

## Results

Not run yet.
