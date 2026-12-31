# ADR 0006: Gateway responsibilities

**Status:** Accepted (2026-12-11). Proposed 2026-12-10. **Revised 2026-12-13** (proposed and accepted the same day): built (#87), with back-channel logout (#29), Redis's setup (#30), methods other than GET with an `Origin` check (#31), refresh-token rotation with one refresh per session at a time (#32), and a real browser's test (#33, #34). **Revised 2026-12-14** (proposed and accepted the same day): TLS in front and rate limiting, through Caddy (#35, #36). **Revised 2026-12-15** (proposed and accepted the same day): a sign-in the gateway no longer knows starts again (#155). **Revised 2026-12-17 by ADR 0018:** services are served under `/api/{service}/`, and a signed-out call there gets 401, not a redirect. **Revised 2026-12-17** (proposed and accepted the same day): built (#198); a refused refresh gets 401 too, and the app then shows the home page with a signed-out notice. **Revised 2026-12-17 by ADR 0020:** a service's declared public reads (GET and HEAD) are forwarded with no token and no session, signed in or not. **Revised 2026-12-18 by ADR 0020:** `If-Match` and `If-None-Match` go to services and `ETag` comes back, so a write can be conditional on the version it was made from. **Revised 2026-12-18** (proposed and accepted the same day): the gateway forwards the raw path and query, never percent-decoded (#217). **Revised 2026-12-19 by ADR 0022:** `SERVICES` gains `quakes`, and quake watch's list is a public read, `quakes=/recent`. **Revised 2026-12-22 by ADR 0025:** `SERVICES` gains `lottery`, and the lottery calculator's games and their math are public reads. **Revised 2026-12-31 by ADR 0025** (accepted 2027-01-01): so are its current jackpots.
**Spike:** S3. Results in `spikes/s3/README.md`; the spike's gateway was `spikes/s3/gateway/`, now under the tag `archive/spike-s3`.

## Context

The plan decides that the gateway handles browser sign-in, and that services only check tokens against the provider's published keys (decisions table). S3 built that gateway in Rust (axum 0.8, `openidconnect` 4.1, Redis), and drove it with a test playing the browser. This ADR lists what the gateway does, and what it leaves to others.

## Decision

**The gateway does:**

1. **Browser sign-in.** It uses the authorization code flow with PKCE (S256), as a confidential client.
   - A random state, kept server-side for 10 minutes and taken once (Redis `GETDEL`). A callback with a state the gateway doesn't know (expired, used or never issued), or Keycloak's `authentication_expired`, starts the sign-in again at `/login`, without `return_to` (revision 2026-12-15, #155).
   - A nonce, checked in the ID token.
   - `?idp=<alias>` passes `kc_idp_hint`, for a "Sign in with LinkedIn" button. Keycloak does the brokering, so the gateway has no code for any particular provider.
2. **The ID token check:** signature, issuer, audience, expiry and nonce, through the library. **It re-fetches the issuer's keys itself on a signature failure,** at most once a minute (10 s in S3), and checks again. `openidconnect` keeps the keys from discovery, so without this every sign-in after a key rotation would fail until a restart.
3. **Sessions, server-side.**
   - Each session lives in Redis under 256 random bits, a new ID at every sign-in.
   - The cookie is `HttpOnly; SameSite=Lax; Secure; Path=/`, named with the `__Host-` prefix over HTTPS, which binds it to the gateway's host.
   - Tokens never reach the browser.
   - **Only a sign-in and a refresh write a session** (revision 2026-12-13). Per-service tokens have keys of their own (`token:{id}:{service}`), so a slow request can't write back a refresh token that was rotated away.
   - **Redis** (revision 2026-12-13, #30): an append-only file synced every second, so a restart of Redis, the gateway or the VM keeps everyone signed in; 128 MB, and since every key has a TTL, pressure drops the keys nearest expiry first (`volatile-ttl`); the default user off, and one ACL user for the gateway, limited to its key prefixes and without dangerous or admin commands. No port is published.
4. **Forwarding, with one token per service** (plan, decisions table).
   - **Under `/api/{service}/`, and 401 when signed out** (revision 2026-12-17, ADR 0018).
   - **The raw path and query** (revision 2026-12-18, #217). The gateway sends a service the path after `/api/{service}/` and the query exactly as the browser sent them, taken from the request's URI. It never percent-decodes them or encodes them again, so an encoded `%2F`, `%3F` or `%23` reaches the service as `%2F`, `%3F` or `%23`, and the service sees, and checks, what the client sent. The route only picks the service, whose name is matched as sent. The URL is parsed once, which resolves dot segments (`..`, and `%2e%2e` in any case) as a browser would; a path that resolves outside the service's URL gets 400; and that parsed URL is what's matched against public reads and what's sent. Before, the gateway forwarded axum's `{*rest}`, which is percent-decoded: an encoded `/` reached the service as a new segment, and `%3F` or `%23` as the start of a query or a fragment the caller never sent.
   - **Public reads** (revision 2026-12-17, ADR 0020): GET and HEAD on a path a service declares in `PUBLIC_READS`, matched after the path is normalized, go with no token, no session lookup and only `Accept`, signed in or not. The pages service's published pages, `pages=/published/*`; quake watch's list, `quakes=/recent` (revision 2026-12-19, ADR 0022); the lottery calculator's games and their math, `lottery=/games`, `lottery=/games/*`, `lottery=/games/*/value`, `lottery=/games/*/curve` and `lottery=/games/*/payout`, and from its slice 3 its current jackpots, `lottery=/current`, then its draws, `lottery=/games/*/draws` (revisions 2026-12-22 and 2026-12-31, ADR 0025).
   - For each service, the gateway exchanges the user's access token for one with that service's audience alone (standard token exchange, RFC 8693). It caches the result per session and service until 30 s before it expires.
   - It forwards the bearer token, and from the browser only `Content-Type` and `Accept`, so bodies keep their meaning (revision 2026-12-13; before, the bearer token alone), and `If-Match` and `If-None-Match`, so a write can name the version it was made from (revision 2026-12-18, ADR 0020). Never the browser's cookies or other headers. Back come the status, `Content-Type`, `Cache-Control`, `ETag` (revision 2026-12-18, ADR 0020) and the body.
   - **Every method,** with bodies streamed both ways, up to 10 MiB (revision 2026-12-13, #31).
   - **Writes need `Origin` equal to the gateway's own** (revision 2026-12-13, #31): every method but GET, HEAD and OPTIONS, and a write with no `Origin` is refused too. `SameSite=Lax` keeps the cookie off cross-site POSTs; this is the second layer.
   - **Not signed in:** every call under `/api/` but a public read gets 401 with the error shape, never a redirect (revision 2026-12-17, ADR 0018); the app then shows the home page with a signed-out notice (ADR 0018).
5. **Token lifetimes.** It refreshes the access token 30 s before it expires. If Keycloak refuses the refresh, it deletes the session, and the request gets 401 (revision 2026-12-17); if Keycloak can't be reached, the session stays and the request gets 503.
   - **Refresh tokens rotate** (decided 2026-12-13, #32): the realm revokes each refresh token once it's used (`revokeRefreshToken`, no reuse), so a stolen one is caught the next time either copy is used.
   - **One refresh per session at a time.** The request that refreshes holds a lock in Redis (`lock:{id}`, 10 s at most); other requests for that session wait for its result, up to 8 s, rather than refreshing with a token that's about to stop working.
6. **Sign-out,** by POST.
   - It deletes the session and clears the cookie.
   - It ends Keycloak's session server to server, with the refresh token. Otherwise the next sign-in would pass through Keycloak without a password.
7. **Local redirects only.** After sign-in it returns the user only to a path on its own site.
8. **Back-channel logout** (revision 2026-12-13, #29). When a Keycloak session ends elsewhere (an admin action, a sign-out in another client), Keycloak posts a logout token to `/backchannel-logout`. The gateway checks it (RS256 under the issuer's keys, fetched again for an unknown key ID at most once a minute; the issuer; its own client as audience; `iat`; the back-channel event; a `sid`; no nonce) and deletes every gateway session started under that `sid`, which it records at sign-in. jsonwebtoken doesn't enforce `iat` itself, so the gateway checks it.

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

**Built** (#87, 2026-12-13, arm64, the local stack from empty), checked in CI by `tools/browser/test.sh`, a real browser (Playwright, Chromium) inside the stack's network:

| Check | Result |
|---|---|
| Sign-in: the gateway, Keycloak's form, back to the page | Pass; whoami names alice by `namuroh_uid`, with `groups: ["whoami"]` |
| The cookie | `HttpOnly`, `SameSite=Lax`; no token reaches the browser |
| A note written with `fetch` from the page, then read back | 201, then listed first |
| A write from another origin, or with no `Origin` | 403 both |
| carol, in no group | Signs in; whoami answers 403 |
| 20 requests at once as the access token nears expiry | All 200; one refresh in the gateway's log, none refused |
| The gateway and Redis restarted | Still signed in, with no request reaching Keycloak |
| Sign-out | Ends both sessions: the next visit shows Keycloak's password form |
| alice's sessions ended through Keycloak's admin API | The gateway's session ends too, within 10 s (back-channel logout) |

The image is 62.6 MB (distroless cc). Its unit tests cover the configuration, local redirects, the `Origin` check, the cookie, the logout token's checks, and the refresh lock: 20 concurrent requests against a fake issuer that rotates its tokens, as Keycloak does, refresh once; without the lock, the same race ends the session.

**Mutation checks.** Each change below was made on purpose, and the tests failed:
- Redis without persistence: the restart check, since the session had to be remade through Keycloak. An earlier version of that check passed anyway, because the browser's Keycloak cookie signed alice back in without a password; it now refuses any request to Keycloak.
- Back-channel logout ignored: the back-channel check.
- The refresh lock removed: the unit test every time. The browser check only sometimes (in 2 of 4 runs), since it depends on the requests' timing; Chromium also holds identical GETs back behind its cache, so the check sends a distinct URL per request, uncached.

**The raw path** (#217, 2026-12-18): the gateway's unit tests send `%2F`, `%3F` and `%23` through axum's own routing to a stub service, which receives them still encoded, with the query unchanged; dot segments, plain, encoded or in mixed case, stop at a service's URL, and `%252e%252e` stays as sent. The browser test sends an encoded `/` through Caddy to the pages service, which receives one segment and answers 400 (a slug it refuses), not 401. Each change below was made on purpose, and a test failed:

- the path taken from axum's decoded `{*rest}` again, in the handler: the browser test's encoded-`/` check (401 for both paths, where 400 is wanted). The unit tests can't reach the handler itself, which needs Redis and an issuer; they cover the function it takes the path from;
- the raw path percent-decoded: 2 unit tests, the raw path and query, and the stub service's;
- no check that the path stays within the service's URL: the dot-segment unit test;
- public reads matched on the raw path, before normalizing: 3 unit tests, the public-read ones.

## Consequences

- **What Keycloak sees per signed-in user:**
  - one code exchange at sign-in;
  - while the user is active, a refresh about every 5 minutes;
  - and an exchange per service used, about every 5 minutes, at about 10 ms each.
- **Redis holds refresh tokens, which are credentials.** It must not be reachable from outside the VM. Losing it signs everyone out of the gateway, though Keycloak's own session may let them back in without a password.
- **Signing out isn't instant at the services.** Tokens already issued stay valid until they expire, up to 5 minutes, since services check tokens locally. That is accepted (decided 2026-12-11): the browser never holds a service token, and sign-out stops the gateway forwarding at once, so a leftover token helps only someone who already stole it, and services are reachable only through the gateway (ADR 0007). A service handling something sensitive can shorten its tokens, or alone ask Keycloak whether each token is still active.
- Outside providers need no gateway change, only Keycloak configuration.

## Open, for Phase 1

- **Back-channel logout.** *Done (revision 2026-12-13, #29):* item 8.
- **Redis.** *Decided (revision 2026-12-13, #30):* item 3.
- **Methods other than GET.** *Done (revision 2026-12-13, #31):* item 4.
- **Concurrent refreshes.** *Decided (revision 2026-12-13, #32):* rotation on, one refresh per session at a time (item 5).
- **Not yet tested:**
  - a gateway restart with sessions intact. *Tested (revision 2026-12-13, #33),* with Redis restarted too;
  - a real browser. *Tested (revision 2026-12-13, #34)*;
  - TLS in front of the gateway. *Tested (revision 2026-12-14, #35):* Caddy, ADR 0017; the cookie takes `__Host-` and `Secure` over HTTPS;
  - rate limiting. *Done at the proxy (revision 2026-12-14, #36):* ADR 0017.
- **The browser's own address for Keycloak.** Locally, the browser test runs inside the stack's network, where `namuroh.test` and `auth.namuroh.test` point at Caddy for the gateway and the browser alike (revision 2026-12-14). A browser outside it, such as a developer's, needs Keycloak and the gateway under names it can reach; production has them (ADR 0014).
