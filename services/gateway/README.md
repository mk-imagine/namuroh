# gateway

The gateway (ADR 0006), in Rust with axum: the only part of the platform that runs the full browser sign-in. It keeps sessions in Redis, never gives a token to the browser, and forwards each request under `/api/` with a token for its service alone. Services check that token themselves (ADR 0007). It serves no pages: Caddy sends it only its own paths, and everything else to the app (`services/app/`, ADR 0018).

## Routes

| Route | What it does |
|---|---|
| `GET /login?return_to=&idp=` | Starts sign-in: the authorization code flow with PKCE (S256), a state and a nonce. `idp` passes `kc_idp_hint`, for a "Sign in with …" button |
| `GET /callback` | Takes the state once, exchanges the code, checks the ID token, and starts a session: a new 256-bit ID in an `HttpOnly; SameSite=Lax` cookie (`__Host-` and `Secure` over HTTPS) |
| `POST /logout` | Ends the session here and Keycloak's, server to server |
| `POST /backchannel-logout` | Keycloak ending a session elsewhere (#29): every gateway session under it ends |
| `/api/{service}/{path}`, any method | Forwarded to the service, as `/{path}`, with a token for its audience alone, exchanged per session and cached until 30 s before it expires (ADR 0018) |
| `GET /api/session` | The signed-in user, for the app: `{"namuroh_uid": "…", "groups": ["…"]}`, `Cache-Control: no-store`. Read from the session's own access token, which the gateway took from Keycloak itself; refreshed first if need be. A hint for what the app shows, such as the admin area; services still check their own tokens (ADR 0007) |
| `GET /healthz` | 200 while Redis answers |

**What's forwarded:** the method, the path after the service's name and the query, both raw, as the browser sent them (#217): never percent-decoded or encoded again, so an encoded `%2F`, `%3F` or `%23` reaches the service as `%2F`, `%3F` or `%23`. Dot segments (`..`, `%2e%2e` in any case) are resolved, as a browser would, and a path that resolves outside the service's URL gets 400. Also the body (streamed, up to 10 MiB, over any service's own limit: the pages service's is 2 MiB, checked at compile time), `Content-Type`, `Accept`, `If-Match` and `If-None-Match` (a write conditional on the version it was made from, ADR 0020), and the bearer token. Never the browser's cookies or other headers. Back come the status, the body (streamed), `Content-Type`, `Cache-Control` and `ETag`.

**Cross-site writes** (#31): every method but GET, HEAD and OPTIONS needs `Origin` equal to the gateway's own. `SameSite=Lax` already keeps the cookie off cross-site POSTs; this is the second layer, and it also refuses writes that send no `Origin`.

**Not signed in:** everything under `/api/` gets 401, `{"error": "not signed in"}`, never a redirect (ADR 0018): a `fetch` that followed one would end at Keycloak's origin and fail without a status. The app sends the browser to `/login?return_to=…` itself. A path the gateway doesn't serve gets 404 with the same shape.

**Public reads:** a service's declared public reads (`PUBLIC_READS`) are the exception. A GET or HEAD whose path on the service, once normalized (dot segments, `%2e`), matches one of its patterns is forwarded with no token, signed in or not: no session is read, no token exchanged, and only `Accept` goes along, so the answer never depends on who asks. The URL matched is the URL sent. Everything else, and every other method, is unchanged. The service treats the same routes as public and checks a token on all others. A public read's answer alone comes back compressed, as the browser's `Accept-Encoding` asks (#259): Brotli (quality 4) or gzip, streamed, with `Vary: Accept-Encoding`. It's the same for every caller, so its size can leak no secret; an answer that depends on the session, the gateway's own included, is never compressed (BREACH).

**A sign-in the gateway no longer knows** (#155): Keycloak's form accepts a password for 30 minutes, but the state lives 10, so a slow sign-in, an old tab or a replayed callback reaches `/callback` with a state that's expired, used or never issued. The gateway logs it and redirects (303) to `/login`; the new sign-in returns to `/`, since `return_to` was lost with the state. With a Keycloak session the new sign-in finishes at once; without one it stops at Keycloak's form, so it can't repeat on its own. The same goes for Keycloak's `already_logged_in` (a form submitted again after it signed in), which reaches the gateway as `error=temporarily_unavailable` with `error_description=authentication_expired`. Every other error from Keycloak still gets 401.

**No log line holds the address or the query of a request to a service** (ADR 0025): a query can be private, such as the other income sent to the lottery's API. An answered request isn't logged. One whose service doesn't answer is, by the service's name and the error, without the address reqwest puts in its message. The one query value the gateway logs is Keycloak's own, the `error` it sends to `/callback` when it refuses a sign-in.

## Sessions in Redis

| Key | Holds | Lives |
|---|---|---|
| `login:{state}` | A sign-in in progress: the PKCE verifier, the nonce, where to return | 10 min; taken once (GETDEL) |
| `session:{id}` | The access and refresh tokens, and Keycloak's session ID | 30 min, extended by each refresh |
| `token:{id}:{service}` | A token exchanged for one service | Until 30 s before it expires |
| `sid:{keycloak sid}` | The gateway sessions under one Keycloak session, for back-channel logout | As its sessions |
| `lock:{id}` | Held during a refresh | 10 s at most |

**Refreshes** (#32): Keycloak rotates refresh tokens, so each works once. A request that finds the access token within 30 s of expiry takes `lock:{id}` and refreshes; other requests for the same session wait for its result instead of refreshing too. Only a sign-in and a refresh write `session:{id}`, and per-service tokens have keys of their own, so no request can write back a refresh token that was rotated away. A refused refresh ends the session; an issuer that can't be reached doesn't.

Redis's own setup (persistence, password, memory) is in `services/redis/`.

## Configuration

| Variable | Holds |
|---|---|
| `ISSUER` | The realm's URL |
| `PUBLIC_URL` | Where browsers reach the gateway; its origin is what `Origin` must equal |
| `CLIENT_ID`, `CLIENT_SECRET` | The gateway's client in the realm. `CLIENT_SECRET_FILE` instead names a file holding the secret, as production hands it over (ADR 0013) |
| `REDIS_URL`, `REDIS_PASSWORD` | `redis://gateway@redis:6379`, and the `gateway` user's password, which goes into the URL; or `REDIS_PASSWORD_FILE`, a file holding it (ADR 0013). A password inside `REDIS_URL` still works, but not with `REDIS_PASSWORD` too |
| `SERVICES` | `name=audience@url`, comma-separated: `whoami=whoami@http://whoami:8080`, served at `/api/whoami/`. `session` isn't a usable name |
| `PUBLIC_READS` | `service=/pattern`, comma-separated, several per service: `pages=/published/*`. A pattern is an absolute path of literal segments (`[A-Za-z0-9._~-]`, not `.` or `..`) and `*`, exactly one non-empty segment. The service must be in `SERVICES`, with a URL that has no path. Unset or empty: none |
| `KEY_REFRESH_MIN_SECONDS` | Least time between fetches of the issuer's keys for an unknown key ID; 60 by default |
| `EXTRA_CA_FILE` | One more CA to trust, in PEM. The local stack sets it to Caddy's own CA (`services/proxy/`); production leaves it unset |

## Tests

```sh
docker build --target test services/gateway   # rustfmt, clippy (warnings are errors), unit tests
tools/browser/test.sh                         # a real browser through the whole stack, behind Caddy over HTTPS (#34, #35)
```

The unit tests cover the configuration, the local-redirect rule, the `Origin` check, the session cookie, the signed-out 401, `PUBLIC_READS` and its matching (GET and HEAD only; dot segments, raw or `%2e`, normalized before matching, so none escapes a pattern), the raw path and query reaching a stub service through axum's own routing with `%2F`, `%3F` and `%23` still encoded, dot segments never leaving a service's URL, a public read's answer compressed as asked (Brotli, gzip or none, `Vary` every time, decoding to the same JSON), a failed request logged without its query, `/api/session`'s reading of the access token, and the back-channel logout token: accepted when valid, refused for another issuer or audience, expiry, no `iat` or one in the future, no `sid`, no or another event, a nonce, another key, and HS256 keyed with the public key. jsonwebtoken doesn't enforce `iat` itself, so the gateway does; a test caught that.
