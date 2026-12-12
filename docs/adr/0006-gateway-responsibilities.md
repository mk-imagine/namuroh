# ADR 0006: Gateway responsibilities

**Status:** Accepted (2026-12-11). Proposed 2026-12-10.
**Spike:** S3. Results in `spikes/s3/README.md`; the spike's gateway was `spikes/s3/gateway/`, now under the tag `archive/spike-s3`.

## Context

The plan decides that the gateway handles browser sign-in, and that services only check tokens against the provider's published keys (decisions table). S3 built that gateway in Rust (axum 0.8, `openidconnect` 4.1, Redis), and drove it with a test playing the browser. This ADR lists what the gateway does, and what it leaves to others.

## Decision

**The gateway does:**

1. **Browser sign-in.** It uses the authorization code flow with PKCE (S256), as a confidential client.
   - A random state, kept server-side for 10 minutes and taken once (Redis `GETDEL`).
   - A nonce, checked in the ID token.
   - `?idp=<alias>` passes `kc_idp_hint`, for a "Sign in with LinkedIn" button. Keycloak does the brokering, so the gateway has no code for any particular provider.
2. **The ID token check:** signature, issuer, audience, expiry and nonce, through the library. **It re-fetches the issuer's keys itself on a signature failure,** at most once a minute (10 s in S3), and checks again. `openidconnect` keeps the keys from discovery, so without this every sign-in after a key rotation would fail until a restart.
3. **Sessions, server-side.**
   - Each session lives in Redis under 256 random bits, a new ID at every sign-in.
   - The cookie is `HttpOnly; SameSite=Lax; Secure; Path=/`.
   - Tokens never reach the browser.
4. **Forwarding, with one token per service** (plan, decisions table).
   - For each service, the gateway exchanges the user's access token for one with that service's audience alone (standard token exchange, RFC 8693). It caches the result per session and service until 30 s before it expires.
   - It forwards only `Authorization: Bearer`, never the browser's cookies or other headers.
5. **Token lifetimes.** It refreshes the access token 30 s before it expires. If the refresh fails, it deletes the session and sends the user to sign in.
6. **Sign-out,** by POST.
   - It deletes the session and clears the cookie.
   - It ends Keycloak's session server to server, with the refresh token. Otherwise the next sign-in would pass through Keycloak without a password.
7. **Local redirects only.** After sign-in it returns the user only to a path on its own site.

**It takes as configuration:** the issuer, its own public URL, its client ID and secret, Redis's URL, and the map of services (name, audience, URL).

**The gateway does not:**
- check tokens for services, or decide who may use what. Each service checks its own token and group (ADR 0007);
- hold user data, or issue `namuroh_uid` (ADR 0004, ADR 0005);
- contain code for any particular outside provider.

## Evidence

S3, locally, from an empty database:
- one password form, then A, then B with no trip to Keycloak;
- the session cookie is httpOnly and 256 bits;
- after sign-out, A and B both lead to Keycloak's password form;
- a first sign-in through the stand-in provider works with `kc_idp_hint`;
- after two key rotations, new sign-ins still work. The gateway's log shows it re-fetching the keys at both ("No matching key found; fetching the issuer's keys again");
- with per-service tokens, A received a token for `svc-a` alone and B for `svc-b`. Each exchange took 8–13 ms in the gateway.

Sizes: a 46.5 MB image (distroless), 1.4 MiB of memory at idle.

## Consequences

- **What Keycloak sees per signed-in user:**
  - one code exchange at sign-in;
  - while the user is active, a refresh about every 5 minutes;
  - and an exchange per service used, about every 5 minutes, at about 10 ms each.
- **Redis holds refresh tokens, which are credentials.** It must not be reachable from outside the VM. Losing it signs everyone out of the gateway, though Keycloak's own session may let them back in without a password.
- **Signing out isn't instant at the services.** Tokens already issued stay valid until they expire, up to 5 minutes, since services check tokens locally. That is accepted (decided 2026-12-11): the browser never holds a service token, and sign-out stops the gateway forwarding at once, so a leftover token helps only someone who already stole it, and services are reachable only through the gateway (ADR 0007). A service handling something sensitive can shorten its tokens, or alone ask Keycloak whether each token is still active.
- Outside providers need no gateway change, only Keycloak configuration.

## Open, for Phase 1

- **Back-channel logout:** Keycloak calls the gateway when a Keycloak session ends (an admin action, a sign-out elsewhere), and the gateway drops every session tied to it.
- **Redis:** persistence or none, a password, and memory limits.
- **Methods other than GET,** request bodies and streaming, and how they're protected against cross-site requests. `SameSite=Lax` already keeps the cookie off cross-site POSTs; an `Origin` check would add a second layer.
- **Concurrent refreshes.** Keycloak doesn't revoke a refresh token when it's used, by default. If that's turned on, two requests refreshing at once would race.
- **Not yet tested:**
  - a gateway restart with sessions intact;
  - a real browser (Playwright);
  - TLS in front of the gateway;
  - rate limiting.
