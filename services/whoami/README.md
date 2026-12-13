# whoami

The skeleton's one service, in Go (#88): it shows the signed-in user and keeps their notes. Its API is `contracts/whoami/` (ADR 0008). So far it holds:

- `contract/`: the Go types generated from the contract, committed for editors and review. `tools/contracts/check.sh --write` regenerates them; builds generate their own.
- `internal/platform/`: the helper every Go service shares (#38). It moves to `libs/go/` once a second Go service needs it (ADR 0012).

The service's own code, and its build, lint and runtime stages, come with #88.

## Tests

```sh
docker build --target test --build-context contract=contracts/whoami services/whoami
```

This runs `go vet` and the tests, with the race detector, against freshly generated types. CI's `whoami` job runs it on every PR that touches `services/whoami/` or `contracts/whoami/`.

## The helper package

`internal/platform` holds:

- **The token check,** ADR 0007's items 1–10 and 12. Item 11, that only the gateway can reach the service, is the network's job.
- **`DecodeJSON`,** which refuses a body of `null`, more than one JSON value, or more than 1 MiB. The generated decoders skip their required-field checks for `null` (ADR 0008, rule 2).
- **`WriteError`,** for every contract's error shape, `{"error": "…"}`.

A handler behind `Checker.Require` gets the user from `platform.UserFrom(ctx)`: the token's `namuroh_uid` and `groups`, the only claims a service may read (ADR 0005).

**Configuration,** from the environment (`platform.ConfigFromEnv`):

| Variable | Holds |
|---|---|
| `TOKEN_ISSUER` | The issuer every token's `iss` must equal: the realm's URL |
| `TOKEN_KEYS_URL` | Where the issuer publishes its keys (JWK set) |
| `TOKEN_AUDIENCE` | This service's audience |
| `TOKEN_GROUP` | This service's group |

**How the check behaves:**
- **Answers:** 401 for a missing or failing token, with `WWW-Authenticate: Bearer`, and 403 for a valid token without the group. The caller gets a short reason; the log gets the full one, never the token.
- **Tokens:** RS256 only. Expiry has 5 s of leeway, and configuration can't set more than 30 s. `namuroh_uid` must be a UUID in canonical lowercase, so each user has one spelling.
- **Keys:** refreshed every 15 minutes. A key ID the service hasn't seen triggers a refresh at most once a minute, counted apart from those. A request over that limit is refused at once rather than held, and no request waits more than 2 s for a refresh.
