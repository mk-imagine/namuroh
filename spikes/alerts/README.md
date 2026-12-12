# Spike: the one alert channel (#80)

**Status:** Run 2026-12-12 (UTC). Checks 1 to 3 pass; the unsubscribe link was tested after.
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

Run on 2026-12-12 between 06:50 and 07:05 UTC, from the console and Cloud Shell (OCI CLI 3.97.1).

| # | Check | Result |
|---|---|---|
| 1 | A published message arrives | **Pass.** Published at 06:51:37; in the inbox, not spam, within a minute. From `noreply@notification.us-sanjose-1.oci.oraclecloud.com`. |
| 2 | An absence alarm fires, then clears | **Pass.** Last heartbeat 06:53:37; FIRING by 06:58:47, and its email arrived by 06:59. Heartbeat posted again at 06:59:46; OK by 07:03:11, with an email for the reset too. |
| 3 | The message says what's wrong | **Pass.** See below. |

Times come from polling the alarm's status about once a minute, so each is accurate to about a minute.

### Timeline

- 06:50 The topic and its email subscription are created; the subscription is Pending until its link is clicked, and the confirmation email arrived in the inbox.
- 06:53:37 The one heartbeat (`namuroh_spike/heartbeat`, dimension `source = cloudshell`, value 1).
- 06:54:55 The alarm is created: `heartbeat[1m]{source = "cloudshell"}.absent(5m)`, severity CRITICAL, pending duration 1 minute, message format `ONS_OPTIMIZED`.
- 06:58:47 FIRING (OK at 06:57:56). The email arrived by 06:59.
- 06:59:46 A second heartbeat.
- 07:03:11 OK (FIRING at 07:02:20). A `FIRING_TO_OK` email arrived.
- 07:04:02 FIRING again, since no heartbeat followed, with a second `OK_TO_FIRING` email. The alarm was deleted at 07:04:15.

### The unsubscribe link and a second subscription (07:19 to 07:23)

- 07:19:42 A second email subscription is created; its confirmation email arrived in the inbox, and both subscriptions are Active.
- The first address follows its unsubscribe link: Oracle's "Confirm Unsubscribe" page names the topic and the subscription, asks for the email address, and reports success.
- 07:21:00 The subscription is gone: the console and the API (`oci ons subscription list`) list only the second, Active. It isn't kept in a deleted state.
- No email tells either address that a subscription ended.
- 07:21:46 "namuroh test alert 2" is published: it reached the second address only.
- 07:22:09 The first address is subscribed again (Pending until its new confirmation link was clicked), and both are Active.

### The alarm's email

- **Subject:** `Alarm: OK_TO_FIRING | CRITICAL | <title> | <time>`. The custom title (`--notification-title`) takes the third place.
- **Body:** name, state, type, severity, the custom summary (`--alarm-summary`) and body (`--body`), the query, the dimensions, the value (`absent(5m)` = 1.00), the alarm's OCID, a dedupe key and a link to the alarm in the console.
- **Time** in both was 06:55:00Z, the first minute without a heartbeat, not when the alarm fired.
- Every email, the test message included, ends with an unsubscribe link. It opens Oracle's "Confirm Unsubscribe" page, which names the topic and the subscription and asks for the email address before unsubscribing.

## Findings

- **The topic is the channel.** Publishing and alarms both arrive within a minute, in the inbox. An alarm emails when it fires and again when it clears, so a fixed problem is visible too.
- **Absence alarms catch silence.** One fired about 5 minutes after the last heartbeat with a 5-minute window, and cleared within about 3.5 minutes of the next one. `absent()` accepts a window from 1 minute to 3 days, so a daily job's heartbeat can use a window of a little over a day.
- **Anyone holding an alert email can end that inbox's alerts.** The unsubscribe page asks for the address, so an accident is unlikely, but it deletes the subscription and nothing tells anyone. With a second subscription, alerts kept arriving at the other address; a check that counts Active subscriptions sees the loss.
- **Write the summary and body for the reader.** They appear near the top of the email; the title appears in the subject.
- **The email's time is the start of the problem,** not the moment it was detected.
- **The `namuroh` tenancy has only its root compartment,** so the topic is there for now; Terraform takes it over (#89).
- **CLI notes:** `oci monitoring alarm list` prints nothing when there are no alarms; there is no `oci monitoring alarm-history` command in 3.97.1 (it's `alarm-history-collection`). Custom metrics go to the `telemetry-ingestion` endpoint.
- **Cloud Shell:** the first start asks whether to run a tutorial; typing reaches the terminal only once its input box has focus.

## Cleanup

- Deleted: the test alarm `spike-heartbeat-absent`. No alarms remain.
- Kept: the topic `namuroh-alerts` and its two email subscriptions (both Active), as the real channel.
- Left: the two data points in the custom namespace `namuroh_spike`. Custom metrics can't be deleted; they age out.
- The browser is closed and its snapshots deleted.
