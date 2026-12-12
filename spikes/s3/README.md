# S3 — Single sign-on through the gateway (spike, throwaway)

> **Archived.** This spike's code is under the tag `archive/spike-s3` (`git checkout archive/spike-s3`), and isn't reused in v2. The Run steps below need that checkout.

See `docs/PHASE_0_SPIKES.md`, S3. Not carried into Phase 1. Builds on S2: its Keycloak image, its migrations, ADR 0004's memory settings.

**Status (2026-12-10):** every pass item passes, locally, from an empty database: 41 checks with one token for all services and 11 with per-service tokens. The cloud database isn't involved, since S3 is about tokens.

## Run (local only)

```sh
python3 -c 'import secrets; keys = ("ADMIN_PASSWORD","SVC_KEYCLOAK_PASSWORD","SVC_KEYCLOAK_APP_PASSWORD","KC_ADMIN_PASSWORD","S3_TEST_PASSWORD","S3_STANDIN_PASSWORD","S3_GATEWAY_SECRET","S3_CHECK_SECRET","S3_BROKER_SECRET"); open(".env","w").write("".join(f"{k}=Pw{secrets.token_hex(12)}\n" for k in keys))'
chmod 600 .env
./run.sh   # starts everything; runs test/sso_test.py with TOKEN_MODE=shared, then exchange
```

Everything talks by compose service name, the test included, and nothing is published to the host. So the URLs a browser sees resolve the same in every container: Keycloak's issuer `http://keycloak:8080/realms/namuroh` and the gateway's callback `http://gateway:8000/callback`. `out/` (gitignored) keeps each run's output.

## Layout

- `realm/namuroh.json`, the realm as code:
  - **`gateway`**: confidential, authorization code flow with PKCE S256, standard token exchange on.
    - Its mappers put `namuroh_uid` into tokens from **Keycloak's user ID** (`oidc-usermodel-property-mapper`, `user.attribute: id`); no attribute is stored.
    - Also `groups`, and audiences `svc-a`, `svc-b` and `svc-c`.
  - **`svc-a`, `svc-b`, `svc-c`**: audience-only clients (`bearerOnly`), one per service.
  - **Test-only clients**, never in a real realm file. Both use direct grants:
    - `s3-check`: 10-second access tokens, token exchange on;
    - `s3-check-nouid`: tokens with no `namuroh_uid`.
  - **The `standin` identity provider** (OpenID Connect, PKCE), with two mappers that put its users in `svc-a` and `svc-b`.
  - `alice` is in `svc-a` and `svc-b`.
- `realm/standin.json`: the stand-in for an outside provider such as LinkedIn. Its client is `namuroh-broker`, and its user `carol` exists only there.
- `gateway/` (Rust, axum 0.8, `openidconnect` 4.1, `redis` 1.8):
  - `/login` starts the authorization code flow with PKCE, a state and a nonce; `?idp=standin` adds `kc_idp_hint`, like a "Sign in with LinkedIn" button.
  - `/callback` takes each state once (Redis `GETDEL`), exchanges the code, checks the ID token and starts a session.
  - Sessions live in Redis under 256 random bits, behind an `HttpOnly; SameSite=Lax` cookie (plus `Secure` on https).
  - `/{service}/…` forwards GETs with a bearer token and nothing else from the browser, refreshing the access token 30 s before it expires.
  - `TOKEN_MODE=shared` forwards the user's own token. `exchange` forwards one exchanged for that service's audience alone, cached per session.
  - `/logout` (POST) deletes the session and ends Keycloak's, server to server, with the refresh token.
- `svc-go/` (services A and C; golang-jwt v5, keyfunc v3) and `svc-py/` (service B; PyJWT 2.15, standard-library HTTP server). Every request goes through the same checklist:
  - RS256 only;
  - this issuer, this service's audience, an expiry required, a 5 s leeway;
  - then a UUID `namuroh_uid` (401 without one) and the service's group (403 without it).
  - Keys refresh every 15 minutes, and on an unknown key ID at most once per `JWKS_MIN_REFRESH_SECONDS` (10 in the test).
- `test/sso_test.py`: plays the browser (a cookie jar, redirects followed hop by hop), and checks every pass item.
- `run.sh`: the whole run.

## Results (2026-12-10, Mac arm64, OrbStack)

From an empty database, `run.sh`: 41 checks pass with `TOKEN_MODE=shared` (`out/test-shared.txt`), and 11 with `exchange` (`out/test-exchange.txt`). The gateway's logs are `out/gateway-shared.log` and `out/gateway-exchange.log`.

| Pass item | Result |
|---|---|
| Sign in once, open A, then B without signing in | A: 6 hops through Keycloak and one password form. B: one hop, no trip to Keycloak. Both identify the user by `namuroh_uid`, which equals Keycloak's user ID |
| C refuses the user | 403 "not in group svc-c" |
| A service called directly, without the gateway | Without a token: 401. With a valid token straight from Keycloak: 200, so the network, not the token, keeps services behind the gateway. Here nothing is published to the host |
| Forged tokens | 401 at A and at B for each kind: signed by another key under the real key ID, `alg: none`, HS256 keyed with the real public key, and a changed payload with the signature kept |
| Expired token | 401 at A and B, with the 5 s leeway |
| No `namuroh_uid` | 401 "no namuroh_uid" (a valid token from `s3-check-nouid`) |
| Another issuer | 401 for a valid token from the `master` realm |
| Sign out, then A and B | Both end at Keycloak's password form. Before signing out, a second gateway session in the same browser had needed no password, so the sign-out did end Keycloak's session |
| Signing key rotated | A new sign-in works, and A and B accept tokens under the new key with no restart. A session from before the rotation keeps working, since the old key stays published |
| First sign-in through the stand-in | Lands on A. The token already carries a `namuroh_uid`: the new namuroh user's ID, not the stand-in's. The users are linked, and B accepts it. Signing in again gives the same `namuroh_uid` |

**Step 4, one token or one per service**, measured both ways:
- **Shared:** A and B receive the same token, whose audience lists every service (`svc-a`, `svc-b`, `svc-c`, plus `account` from Keycloak's default roles). So any service can replay a user's token at any other.
- **Per service** (standard token exchange, RFC 8693): A receives a token for `svc-a` alone and B for `svc-b`, and B refuses A's token.
  - Each exchange takes about 10 ms (median 11 ms of 20, max 13; in the gateway, 8–13 ms).
  - The gateway caches the result per session and service, so it costs one exchange per service per access-token lifetime (5 minutes).
  - The audiences are static, so the gateway still gets a token for C, and C refuses by group. A token for C could be made impossible to get by deriving audiences from client roles granted through groups (not tried).

### Findings

- **The gateway has to re-fetch the issuer's keys itself.** `openidconnect` keeps the keys from discovery. After a rotation it would refuse every new ID token, so every sign-in would fail until a restart. The gateway re-discovers on a signature failure, at most once per `JWKS_MIN_REFRESH_SECONDS`, and checks again. The rotation check covers this, and the gateway's log shows it at both rotations: "ID token signature: No matching key found; fetching the issuer's keys again".
- **Count routine key fetches apart from fetches for an unknown key ID.** My first Python cache counted both against one limit. It then refused tokens under a new key for up to the limit after any routine fetch: up to a minute with a 60 s limit. Go's keyfunc counts them apart (a token bucket for unknown key IDs only), and B now does the same.
- **PyJWT's `PyJWKClient` refetches on every unknown key ID, with no limit**, so junk tokens would make each service hit Keycloak once per request. B uses its own small cache instead.
- **A junk key ID can delay a rotation by up to the limit.** It spends the allowance, so a real new key right after it is refused until the limit passes: 9.7 s here, with a limit of 10. The rotation procedure avoids this:
  1. add the new key as passive. Keycloak should then publish it without signing with it (not tested here);
  2. wait longer than the services' routine refresh (15 minutes);
  3. make it active.

  Every service then knows the key before any token uses it, and the unknown-key-ID path is only a fallback.
- **Sign-out has limits.** It ends the gateway's session and Keycloak's (back-channel, with the refresh token). But:
  - Services check tokens locally, so a token already issued stays valid until it expires (up to 5 minutes), and so do other gateway sessions' tokens from the same Keycloak session. Keycloak's back-channel logout, calling the gateway so it can drop every session for that Keycloak session, would close the second gap (Phase 1).
  - The outside provider's own session survives. Signing in again through the stand-in showed no password form, as LinkedIn would stay signed in.
- **First sign-in through an outside provider:**
  - Keycloak created and linked the user with no extra page, because the stand-in sends a username, an email and names. A provider that sends less would get Keycloak's "review profile" page.
  - The groups that let such users into A and B come from mappers on the provider. Phase 1 decides which groups a new user gets, by provider or for everyone.
- **Plain HTTP between containers works with Keycloak.** Its cookies and sign-in forms worked over `http://keycloak:8080`, since the realm requires TLS only for public addresses (`sslRequired: external`).

### Sizes and memory (idle, after the run)

| | Image | Memory |
|---|---|---|
| Gateway (Rust, distroless cc) | 46.5 MB | 1.4 MiB |
| A and C (Go, distroless static) | 9.7 MB | 2.9 and 4.6 MiB |
| B (Python 3.14 slim) | 207 MB | 27.8 MiB |
| Redis 8.12.2 (alpine), no persistence | 134 MB | 9.2 MiB |
| Keycloak (S2's image, heap capped) | 660 MB | 654 MiB of its 1400 |

## For the ADRs (token contents, gateway responsibilities, per-service checklist)

- **The claims contract:** services may read `iss`, `aud`, `exp`, `namuroh_uid` and `groups`, and nothing else.
- **The per-service checklist**, as both languages implement it here:
  - RS256 only;
  - the issuer and key URL from configuration;
  - this service's audience;
  - an expiry, with a few seconds of leeway;
  - a UUID `namuroh_uid` (401 without one), then the group (403 without it);
  - keys refreshed on a timer, plus a rate-limited refresh for unknown key IDs, counted apart;
  - reachable only through the gateway, by network.
- **The gateway:**
  - PKCE, a one-time state and a nonce;
  - the ID token checked, re-fetching keys when they rotate;
  - a 256-bit session ID in an `HttpOnly; SameSite=Lax; Secure` cookie;
  - tokens never sent to the browser, and only the bearer token forwarded;
  - refresh before expiry;
  - sign-out that ends Keycloak's session;
  - `return_to` limited to local paths.
- **To decide:** one token or one per service (step 4); the rotation procedure; back-channel logout; which groups new users get.

## Not yet done

- The gateway restarting with sessions intact (Redis here keeps nothing on disk).
- A real browser (Playwright). The test plays one with a cookie jar, so browser cookie rules such as SameSite are not exercised.
- Role-based audiences, so a token for a service can't be had without its group.
