# proxy

The front door (ADR 0017): Caddy, the only thing on the VM the web reaches, on ports 80 and 443. Built with its rate-limit plugin ([caddy-ratelimit](https://github.com/mholt/caddy-ratelimit), pinned by commit); the config is `Caddyfile`, not Docker labels, so this container never holds the Docker socket.

## What it does

| Name | Goes to |
|---|---|
| `SITE_HOST` (`namuroh.com`; locally `namuroh.test`) | By path (ADR 0018): `/login`, `/callback`, `/logout`, `/backchannel-logout`, `/healthz` and `/api/*` to the gateway; everything else to the app's server (`services/app/`). These paths are reserved: no app route or page uses them |
| `www.` + `SITE_HOST` | A permanent redirect to `SITE_HOST` |
| `AUTH_HOST` (`auth.namuroh.com`; locally `auth.namuroh.test`) | Keycloak: only `/realms/namuroh/*`, `/resources/*`, `/.well-known/*` (#141); `/robots.txt` Caddy answers itself, disallowing every crawler. Everything else, the admin console, the admin API and the master realm among them, answers 404 |

- **HTTPS only** (#35). Plain HTTP answers only Let's Encrypt's check and redirects everything else to HTTPS; every answer carries HSTS (`max-age` a year) and no `Server` header.
- **Certificates** (`TLS_MODE`): `acme` gets and renews them from Let's Encrypt alone, matching the CAA record (ADR 0014), with no fallback CA; `local` uses Caddy's own CA, for the local stack. They live in `/data`, on the VM's data volume in production.
- **Rate limits** (#36), per client address, which only Caddy sees: `/login` and `/callback`, and Keycloak's password form, 20 a minute (`RATE_SIGN_IN`); everything on the site's name, the app's files included, 600 a minute (`RATE_SITE`). Keycloak's token endpoint isn't limited: every refresh and token exchange comes from the gateway, one address for every user.
- **`rate_limit` is ordered before `handle`,** not `reverse_proxy`: the site's name splits through `handle` blocks, which come early in Caddy's order and would otherwise run first and skip the limits. `caddy adapt` shows the order; the browser test's rate-limit check proves it.
- **The app's own headers** (CSP, caching) come from the app's server (`services/app/Caddyfile`); this one adds HSTS and drops `Server` on every answer.
- **Compression** (#259): none here. On the site's name, the app's server compresses its files, and the gateway its public reads, the only answers there that are the same for every visitor; the rest, sign-in and every answer that depends on the session, goes as sent. Each upstream sees the browser's own `Accept-Encoding` (`compression off`): by default Caddy asks for gzip when a browser asks for nothing and unzips the answer itself, which does the work twice and sends a plain file under its compressed copy's ETag. On Keycloak's name, Keycloak gzips its theme's files under `/resources/` itself but sends no `Vary: Accept-Encoding` with them, so Caddy adds it there. The realm's pages stay as sent: the sign-in form carries the sign-in's own codes beside text from the request, such as the username, so a compressed size could leak them (BREACH).
- **The log holds no query** (ADR 0025). Caddy writes no access log here, but it logs a request that fails, its upstream down or the answer cut off midway, with its whole address and headers. A query is the visitor's own, such as the other income sent to the lottery's API, or a sign-in's codes, so the filter on both logs ends each logged address, and the `Referer`, at its path: `?REDACTED`. The app's server logs only its own failures, and has no such filter: no screen puts private values in its address.
- **Nor its own health check.** The health check asks Caddy's admin endpoint every 2 s, and Caddy logs each request to it at INFO: about 40,000 lines a day, which would push real failures out of the container's log sooner. So Caddy's core, that endpoint included, logs from warnings up, and its apps (HTTP, TLS, the local CA) from INFO up. A request the endpoint refuses is an error, and is logged. The endpoint listens on the container's loopback alone, and nothing but the health check asks it. The core's routine lines, such as "serving initial configuration", go too.

## In the local stack

The whole stack runs over HTTPS, as production does. Inside the stack's network, `namuroh.test`, `www.namuroh.test` and `auth.namuroh.test` are aliases for Caddy, so the gateway reaches Keycloak by its public name, and Keycloak's issuer is `https://auth.namuroh.test/realms/namuroh`.

Caddy's local CA isn't trusted by anything by default. `proxy-ca`, a one-shot step, copies its root certificate, and only that, into a volume the gateway reads (`EXTRA_CA_FILE`). Caddy's own data volume, which holds the CA's private key, is never shared. The browser test accepts the local certificates (Playwright's `ignore_https_errors`).

## Tests

`tools/browser/test.sh` runs the stack behind Caddy and checks:
- the redirects from HTTP and `www`, and HSTS on the gateway and on Keycloak;
- the session cookie's `__Host-` prefix and `Secure`;
- the rate limit: 25 sign-in requests from one client to a fresh proxy, 20 let through and 5 refused with 429;
- the log: a request with a private query, answered, refused, and failed with its service down and then with the gateway down, leaves its value in no service's log; the proxy's log holds no line of its own health check, but the failed request, and one its admin endpoint refused;
- compression (#259): Keycloak's theme stylesheets gzipped when asked, with `Vary: Accept-Encoding` every time, and its sign-in form never; a browser that asks for no encoding gets each of the app's files with its own ETag;
- Keycloak's exposure (#141): `/admin/`, `/admin/master/console/`, the master realm's discovery document and token endpoint, the admin API, and `..` paths into the master realm or the console answer 404; the namuroh realm's discovery document answers 200.

The stack's own proxy lets the browser make 1000 sign-in requests a minute (`tools/browser/compose.yaml`), so its sign-ins never meet the limit (#213). The limit is checked against a second proxy the test starts for it alone: the same image and Caddyfile, with no `RATE_` variable, so production's limits, on the same network with the same upstreams. Fresh, it holds no counts from earlier clients (Docker gives a freed address to the next container, so a new client could otherwise inherit them), and lets exactly 20 of 25 through. Two clients at once, at different addresses, made 15 requests each with none refused: the limit is per address, not global.
