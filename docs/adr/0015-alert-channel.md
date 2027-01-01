# ADR 0015: The alert channel

**Status:** Accepted (2026-12-12). Proposed the same day. **Revised 2026-12-15** (proposed and accepted the same day): what `absent()` means, after the absence alarms flapped. **Revised 2026-12-15** (proposed and accepted the same day): a daily or monthly job's age is posted by the hourly check (#90). **Revised 2026-12-16** (proposed and accepted the same day): Oracle's own metrics for the database's sessions and storage (#64). **Revised again 2026-12-16** (proposed and accepted the same day): Keycloak's memory (#24); a count posted as each hour's increase fires once and clears, so it neither flaps nor stays firing; the database's metrics verified in production. **Revised again 2026-12-16** (proposed and accepted the same day): Keycloak down, from the deployer's runs (#175). **Revised 2027-01-01 by ADR 0014** (proposed and accepted the same day): a certificate's value is the share of its lifetime left, not its days.
**Spike:** the alerts spike (#80). Results in `spikes/alerts/README.md`.

## Context

Accepted ADRs already depend on alerts:
- Oracle's warnings before it stops or deletes an Always Free database (ADR 0001).
- A backup that didn't happen (ADR 0009, #50).
- Sessions running out (ADR 0010, #64).
- Keycloak's memory (ADR 0004, #24).
- A certificate close to expiry (ADR 0014).
- Spending above $0 (the plan's budget).

Some failures make no noise at all: a backup job that never starts, a VM that's gone, a check that crashed. An alert that waits for a failing job to send it never comes.

The domain takes and sends no mail (ADR 0014).

## Decision

**One channel for production: the OCI Notifications topic `namuroh-alerts`,** in the `namuroh` tenancy. Every production alert goes through it. `qweezy` keeps its own topic for the development databases (ADR 0001).

**The topic delivers by email, to two addresses.** Every email ends with an unsubscribe link. It opens a page that asks for the address before unsubscribing, so an accident is unlikely, but anyone holding one of the emails can do it. It deletes the subscription, and nothing announces it. With two subscriptions, losing one (to that page, a mail filter, or a deletion in the console) cuts off one inbox, and the other still gets every alert, including the warning about the first. The addresses live in the console, and later in Terraform's untracked variables, not in the repo. Mail comes from Oracle (`noreply@notification.us-sanjose-1.oci.oraclecloud.com`), so the domain's no-mail records don't matter.

**Alerts reach the topic in two ways:**
- **Oracle's own events,** through Events rules: the four Always Free database warnings (ADR 0001), and any later ones.
- **Heartbeats with alarms,** for the project's own jobs and checks. Each one posts a metric to OCI Monitoring, in the namespace `namuroh`, every time it runs: a backup's age, the session count, Keycloak's memory, the share of its lifetime a certificate has left (revision 2027-01-01, ADR 0014). Its alarm publishes to the topic on a bad value, and also when the metric stops arriving (MQL's `absent()`). The second trigger catches the silent failures: a job that never ran, a crashed check, a dead VM. Where Oracle already posts a metric for a resource, as `Sessions` and `StorageUsed` for the database (namespace `oci_autonomous_database`), its alarm reads Oracle's metric instead, with an absence alarm of its own (#64).

**A daily check watches the subscriptions.** It posts the number of Active email subscriptions on the topic; its alarm fires below 2, or when the count stops arriving.

**The budget emails both addresses directly.** Oracle documents budget alerts as email only.

**Every alarm's message is written for the reader:**
- The title starts with `namuroh:` and names the problem. It becomes part of the subject (`Alarm: OK_TO_FIRING | CRITICAL | <title> | <time>`).
- The summary says what's wrong; the body says what to do. Both appear near the top of the email.

**Terraform takes over** the topic, its subscriptions, the alarms, the Events rules and the budget (#89). Until then, the topic and its subscriptions are set in the console.

## Evidence

The spike, run 2026-12-12 in the `namuroh` tenancy:

| Check | Result |
|---|---|
| A message published to the topic | Arrived within a minute, in the inbox, not spam |
| Confirming the subscription | Pending until its emailed link was clicked; the confirmation arrived in the inbox |
| An absence alarm (`heartbeat[1m]{source = "cloudshell"}.absent(5m)`, 1-minute pending duration) | Fired about 5 minutes after the last heartbeat, and its email arrived within a minute |
| The heartbeat resumes | The alarm cleared within about 3.5 minutes, with a `FIRING_TO_OK` email |
| The alarm's email | Carried the custom title in its subject, then the summary, body, query, dimensions, value and the alarm's OCID |
| A second subscription | Confirmed from its inbox; both Active |
| The unsubscribe link, followed | Asks for the address, then deletes the subscription: the console and the API list only the other. No email says so |
| A message published after that | Reached the remaining address only |
| The first address subscribed again | Pending until its new confirmation link was clicked, then Active |

Oracle's docs (read 2026-12-12):
- Always Free includes 1,000 notification emails and 1 million HTTPS notifications a month, and 500 million Monitoring data points ingested.
- `absent()` is 1 while the query's interval holds no point. Its argument, from 1 minute to 3 days, is only how long a silent stream is still tracked, not how long it must be silent (revision 2026-12-15). So an absence alarm's interval spans at least two of its metric's posts, and the silence it waits for is its pending duration, at most an hour.
  - **Why:** the spike posted every minute, so `[1m]` fit there. Production's deployer posts every 5 minutes, and its `[1m]` alarm fired and cleared every few minutes on the night of 2026-12-14, while every heartbeat arrived.
- Notifications also delivers to Slack, PagerDuty, SMS, HTTPS and functions.
- Budget alerts are documented as email only.

## Consequences

- **Every alert is an email.** No paging; a phone's mail app is the pager.
- **An alarm emails twice:** when it fires, and when it clears. A fixed problem is visible too.
- **A value posted by a job that also changes what it measures is read under that job's lock.** The deployer stops Keycloak during a deploy, so `keycloak_up` is read only after the deploy, never during one; a reading taken mid-deploy would be a false alarm.
- **A dead VM fires every absence alarm at once,** since every heartbeat comes from it. Several emails arrive together; their common cause is plain.
- **Each check's absence window is a little over its interval,** at most 3 days. A daily or monthly job's age is posted by the hourly check instead (`drill_age_days`, `keepalive_age_hours`), since an absence alarm's interval must span two posts (revision 2026-12-15, #90).
- **An alarm that flaps uses up the 1,000 free emails.** Pending durations and absence windows keep alarms from flapping.
- **The email's time is when the problem began,** not when the alarm fired: 06:55 for a heartbeat that stopped after 06:54, though the alarm fired at about 06:58.
- **The VM needs two permissions** through its instance principal: posting metrics in the `namuroh` namespace, and reading the topic's subscriptions.
- **The topic is in the root compartment** for now: the `namuroh` tenancy has no other compartment yet.
- **Adding a channel later** (Slack, a phone) is one more subscription; nothing that sends changes.

## Alternatives considered

- **Email straight from each check,** through SMTP or OCI Email Delivery. Needs a sending domain, and namuroh.com sends no mail (ADR 0014). It also can't report a job that never ran.
- **A monitoring stack on the VM** (Prometheus with Alertmanager, or Grafana). Dies with the VM it watches, so it can't report the VM's loss, and it takes memory on a small Always Free VM.
- **An outside dead-man's switch** (such as Healthchecks.io). Would also catch an Oracle-wide outage, but adds another account, and another place alerts come from.
- **One subscription with the daily check alone.** If the only subscription goes, the check has nowhere to send its alert.
- **One subscription, and accept the risk.** Losing it would silence every alert, unnoticed.

## Not yet verified

- That Oracle's Always Free database warnings arrive through an Events rule (ADR 0001). The events haven't fired yet.
- That Oracle emits `oci_autonomous_database` metrics for an Always Free database, and what `Sessions` counts. *Verified 2026-12-16 (#64):* it does, every minute for `Sessions` and hourly for storage; `Sessions` counts every user session toward the 30, Oracle's scheduler and Data Pump sessions included, and no background processes.
- Whether Oracle's budget event (`com.oraclecloud.budgets.createtriggeredalert`) could also bring budget alerts to the topic.

## Open for Phase 1

- **Each check's metric, threshold and window:** backup age (#50), the session count (*done, revision 2026-12-16:* Oracle's `Sessions`, more than 24 for 10 minutes, #64), Keycloak's memory (*done, revision 2026-12-16:* six values from the hourly check, `source = backup-check`; samples for the heap and anonymous ratios, hourly increases for OOM kills, restarts, full GCs and GC pause time, with an absence alarm of their own, since they stop when Keycloak does while the check keeps posting, #24), the share of its lifetime a certificate has left (*done, revision 2027-01-01, ADR 0014:* `certificate_left_ratio` from the hourly check, below 0.25, with an absence alarm of its own), and the subscription count.
- **Keycloak down** (*done, revision 2026-12-16, #175:* every deployer run posts `keycloak_up` beside `deploy_ok`, in the same post: 1 when the runtime Keycloak runs and its latest healthcheck, from Docker's health log, passed, else 0. Read at the end of the run while holding the deploy lock, so a deploy's owner run, which stops Keycloak on purpose, is never seen, and a pass that finds the lock taken posts nothing. The alarm fires when every value in 10 minutes is 0, for 5 minutes: 9 to 16 minutes after Keycloak stops; a lone 0 never fires it. No absence alarm of its own: the deployer's covers it. Not covered yet: the sign-in path through the proxy, and the other services' health.)
- **The VM's policy statements,** limited to the `namuroh` metric namespace and the topic.
- **Severity, and repeats:** whether a firing alarm emails again until it clears.
- **The Events rule** for production's database warnings, created with the database.
- **Terraform's import** of the existing topic and subscriptions (#89): a re-created email subscription must be confirmed again.
