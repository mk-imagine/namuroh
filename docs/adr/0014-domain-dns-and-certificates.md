# ADR 0014: The domain, DNS and certificates

**Status:** Accepted (2026-12-12). Proposed the same day. **Revised 2027-01-01** (proposed and accepted the same day): the expiry alert made exact: what it measures, the share of the lifetime left at which it fires, and why a share.
**Spike:** none. The checks below were run against Dynadot's nameservers, and the records were changed by hand in Dynadot.

## Context

namuroh.com is registered at Dynadot, which also serves its DNS (`ns1` and `ns2.dyna-ns.net`). Registration there includes DNS hosting.

On 2026-12-11, the domain was in Dynadot's parking mode. A wildcard pointed every name, made-up ones included, at Dynadot's parking server (185.53.179.149), which answered HTTP with 410. v1's records were gone. Mail records pointed at Dynadot's mail hosting: MX, SPF, DKIM (`default._domainkey`) and DMARC (`_dmarc`, with `p=none`). The domain uses no mail.

Production runs on one VM (the plan), with a reverse proxy in front of the gateway and Keycloak (#35). The VM can be lost and rebuilt (the plan's exit criteria).

## Decision

**DNS stays at Dynadot, with records set by hand.** Production needs about four records, and they almost never change. This ADR's record list is the source; a change to the records is a PR that updates the list, then the change in Dynadot, then a check against both nameservers.

**The domain takes and sends no mail.** Its records say so, so no one can pass off mail as namuroh.com.

**Production's VM gets a reserved public IP,** created by Terraform (#89). A reserved IP outlives the instance it's assigned to, so a rebuilt VM keeps the address and DNS doesn't change.

**Three names, one address:**
- `namuroh.com`: the gateway.
- `auth.namuroh.com`: Keycloak. Its issuer is `https://auth.namuroh.com/realms/<realm>` (ADR 0005). Its own host keeps Keycloak's pages and cookies apart from the gateway's.
- `www.namuroh.com`: redirected to `namuroh.com` by the reverse proxy.

**The records:**

| Name | Type | Value | When |
|---|---|---|---|
| `namuroh.com` | MX | `0 .` (accepts no mail, RFC 7505) | Set 2026-12-11 |
| `namuroh.com` | TXT | `v=spf1 -all` | Set 2026-12-11 |
| `_dmarc.namuroh.com` | TXT | `v=DMARC1; p=reject` | Set 2026-12-11 |
| `namuroh.com` | CAA | `0 issue "letsencrypt.org"` | Set 2026-12-11 |
| `namuroh.com` | A | The reserved IP | At cutover |
| `auth.namuroh.com` | A | The reserved IP | At cutover |
| `www.namuroh.com` | A | The reserved IP | At cutover |

No wildcard: a name not listed doesn't resolve.

**Certificates come from Let's Encrypt only,** issued and renewed by the reverse proxy through ACME, with no DNS credentials.
- Let's Encrypt checks control of each name over port 80 (HTTP-01) or port 443 (TLS-ALPN-01); the proxy uses whichever works.
- Visitors use HTTPS only. Port 80 answers only Let's Encrypt's check, and redirects everything else to HTTPS. Responses carry HSTS, so browsers keep to HTTPS.
- The proxy is set to Let's Encrypt alone, with no fallback CA, matching the CAA record.
- An alert fires when less than a quarter of a certificate's lifetime is left, so a renewal that keeps failing is seen 11 to 22 days before it matters (revision 2027-01-01).
  - **What it reads:** the VM's hourly check (ADR 0009) asks the proxy for each of the three names, as a visitor's browser does, and posts the worst one's share of its lifetime left, `certificate_left_ratio` (ADR 0015).
  - **A certificate a visitor can't or shouldn't get posts 0:** expired, for another name, not from Let's Encrypt, or none at all. A name the proxy doesn't answer for posts nothing, and an alert of its own fires after about 3 hours.
  - **Why a quarter:** the proxy renews at a third left, so a renewal that works never reaches it, and one that fails has been tried for days.
  - **Why a share, not days:** Let's Encrypt is shortening its certificates from 90 days to 64, then 45. A fixed 22 days would fire before a 64-day one's normal renewal even starts, at 21.

## Evidence

Checked 2026-12-11 against both of Dynadot's nameservers:

| Check | Result |
|---|---|
| Before the change | Parking: every name, made-up ones included, resolved to 185.53.179.149, which answered HTTP with 410 and had no HTTPS. MX, SPF, DKIM and DMARC pointed at Dynadot's mail hosting |
| After the change (serial `2026121103`) | Both nameservers return the four records above. `namuroh.com` and made-up names no longer resolve |
| Nameserver reliability | 60 of 60 queries answered. Two first lookups of new names returned SERVFAIL before the change, then answered |
| Reserved public IPs (Oracle's docs) | "The object is persistent and exists beyond the lifetime of the instance it's assigned to"; "You can unassign it and then reassign it to another instance whenever you like" |

Checked 2027-01-01, for the expiry alert:

| Check | Result |
|---|---|
| When Caddy 2.11.9 renews (its library's source, CertMagic 0.25.6) | At a third of the lifetime left, or at the time Let's Encrypt suggests (ACME renewal information), whichever comes first. It looks every 10 minutes, and tries a failed renewal again after 1 minute, then less often, up to 6 hours apart |
| What Let's Encrypt suggests (the source of Boulder, its server) | A time between 0.34 and 0.32 of the lifetime left |
| Let's Encrypt's lifetimes ([its announcement](https://letsencrypt.org/2025/12/02/from-90-to-45), 2025-12-02) | 90 days now; 64 for certificates issued from 2027-02-10; 45 from 2028-02-16 |
| The three names' certificates | 90 days, 2026-12-14 to 2027-03-14, from Let's Encrypt. They renew about 2027-02-12, so the next ones are 64-day |

| Lifetime | Renewal starts, days left | The alert fires, days left | Days of failures before it |
|---|---|---|---|
| 90 days | 30 | 22.5 | 7.5 |
| 64 days | 21.3 | 16 | 5.3 |
| 45 days | 15 | 11.25 | 3.75 |

## Consequences

- **namuroh.com resolves nowhere until cutover.** Nothing runs there yet.
- **DNS changes are by hand,** and rare. The check after each one (`dig` against `ns1` and `ns2.dyna-ns.net`) catches a typo; Dynadot took a few minutes to publish.
- **Adding mail later** means replacing the MX, SPF and DMARC records.
- **Changing CA later** means changing the CAA record first.
- **Let's Encrypt limits how often a name gets a new certificate.** The proxy keeps its certificates on the VM's data volume; a rebuilt VM without them requests new ones, well within the limits for an occasional rebuild.
- **The reserved IP's price isn't in Oracle's docs.** The `namuroh` tenancy's billing shows it once it exists.

## Alternatives considered

- **OCI's DNS, managed by Terraform.** Supports CAA, but means moving the nameservers, for records that almost never change. Its price was unverified (Oracle's price list refused automated reading).
- **Cloudflare in front.** Would mean moving DNS.
- **Keycloak under a path on `namuroh.com`.** One name, but Keycloak and the gateway would share an origin.
- **Let's Encrypt's DNS check.** Needs a Dynadot API key on the VM, which could rewrite every record; its gain, wildcard certificates, isn't needed.
- **A fallback CA** such as ZeroSSL. Survives a Let's Encrypt outage, but trusts one more CA to issue for the domain. Renewal starts with a third of the lifetime left, 30 days of today's 90, and the expiry alert covers a long outage.
- **A paid certificate, or Oracle's load balancer with Oracle's certificate service.** Renewal or import by hand, as certificate lifetimes shrink; the free load balancer is also capped at 10 Mbps.

## Open for Phase 1

- **The reverse proxy and its settings** (#35): Caddy is the likely choice; its settings pin Let's Encrypt, send HSTS and redirect `www`.
- **The realm's name,** which fixes the issuer URL.
- **IPv6:** no AAAA records for now.
- **The cutover:** add the three A records once production's reverse proxy runs on the reserved IP, then check both nameservers. Let's Encrypt's check needs the names to resolve, so the proxy gets its certificates only after this step.
