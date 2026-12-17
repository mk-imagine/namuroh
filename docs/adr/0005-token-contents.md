# ADR 0005: Token contents, the claims contract

**Status:** Accepted (2026-12-11). Proposed 2026-12-10. **Revised 2026-12-17** (proposed and accepted the same day): one group, `admin`, isn't a service's (ADR 0018, #198).
**Spike:** S3. Results in `spikes/s3/README.md`.

## Context

Each service checks its tokens itself, and services are written in several languages. The plan keeps a later change of sign-in provider cheap by having services depend on a short, named list of claims and nothing else ("Keeping a later switch cheap"). This ADR is that list. S3 ran it end to end: one Go and one Python service, tokens issued through the gateway, and an outside provider.

## Decision

**The token.** Each service receives a JWT access token, signed with RS256 by the issuer it is configured with. The header's `kid` names the signing key. The token is meant for that service alone, because the gateway exchanges the user's token for each service (plan, decisions table; ADR 0006).

**Services may read these claims and no others:**

| Claim | Meaning | The service must |
|---|---|---|
| `iss` | The issuer | Require it to equal its configured issuer |
| `aud` | The audience | Require its own audience, named after the service (`svc-a`). Per RFC 7519 it may be a string or an array: the exchanged tokens in S3 had the string `svc-a` |
| `exp` | The expiry | Require it. Access tokens last 5 minutes |
| `namuroh_uid` | The user | Require a UUID, and identify the user by it alone |
| `groups` | What the user may use | Require the service's own group. These are short names, one group per service, named after it. One group isn't a service's: `admin`, which the app shows its admin area to (ADR 0018); services that serve the admin area require it themselves (ADR 0007) |

**Not in the contract:** `sub`, `preferred_username`, `email`, `name`, `given_name`, `family_name`, `realm_access`, `resource_access`, `azp`, `sid`, `scope`, `acr`, `typ`.
- `sub` equals `namuroh_uid` today, but only because both come from Keycloak's user ID. A different provider's `sub` would differ.
- The rest are Keycloak's, or are personal details no service has needed yet.
- Adding a claim means changing this ADR, so every service and any future provider learns of it.

**New users get no groups** (decided 2026-12-11). Each user is added to a service's group by hand, in Keycloak. Otherwise anyone who can sign in through an outside provider would reach services automatically. S3's group mappers on the stand-in provider were for the test only.

**Where each claim comes from in Keycloak.** This mapping is the part that changes with a provider:
- `namuroh_uid`: the User Property mapper (`oidc-usermodel-property-mapper`, `user.attribute: id`), Keycloak's user ID. Nothing is stored for it (plan, decisions table). An outside provider's users get one too, at their first sign-in (S3).
- `groups`: the Group Membership mapper (`oidc-group-membership-mapper`, `full.path: false`).
- `aud`: one Audience mapper per service on the gateway's client (`oidc-audience-mapper`, `included.client.audience`), and one audience-only client per service. Token exchange then narrows the audience to the one service.
- `iss` and `exp`: Keycloak sets them. The issuer is the realm's URL.

## Evidence

From S3, locally, run from an empty database in both token modes:
- With one shared token, A and B both received a token whose `aud` was `["svc-a", "svc-b", "svc-c", "account"]`. With per-service tokens, A received `"svc-a"` and B `"svc-b"`.
- Both services identified the user by `namuroh_uid`, equal to Keycloak's user ID (alice) and, for a user from the stand-in provider, to the new namuroh user's ID, not the provider's.
- Refused with 401:
  - at A and B, an expired token;
  - at A, a token without `namuroh_uid` and a token from another realm (not tried at B);
  - at B, A's per-service token.
- C refused, with 403, a user outside its group.

## Consequences

- A new provider must reproduce five claims, and keep each user's `namuroh_uid` (ADR 0004's exit path).
- Access is group membership in Keycloak. A change takes effect at the user's next token, within 5 minutes.
- Services can't show a user's name or email from the token. If one needs them, it looks them up by `namuroh_uid`: from the gateway for the current user, or from a profile service for anyone. Names and emails then stay out of every service's tokens and logs.
- Keycloak adds `account` to the audience, through its default roles. Services ignore audiences other than their own.

## Open, for Phase 1

- **Audiences from groups.** A role on each service's client, granted through its group, would put a service's audience in a user's token only for members. Then the gateway couldn't get a token for C at all. Not tried; services check the group either way.
- **A profile lookup,** when a service first needs names or emails (issue #28).
