# ADR 0007: The per-service auth checklist

**Status:** Accepted (2026-12-11). Proposed 2026-12-10. **Revised 2026-12-13** (proposed and accepted the same day): the tests every service passes are the conformance suite, run in CI (#37); Go's helper package is built (#38). **Revised 2026-12-16** (proposed and accepted the same day): passive keys confirmed, and the rotation's runbook (#40). **Revised 2026-12-17** (proposed and accepted the same day): TypeScript's token library is chosen and checked (#39). **Revised 2026-12-19** (proposed 2026-12-18, accepted 2026-12-19): Rust's token library is chosen and checked (#39). **Revised 2026-12-22** (proposed 2026-12-20, accepted 2026-12-22): Python's token check as a server: PyJWT, with a key cache of its own (#201).
**Spike:** S3. Results in `spikes/s3/README.md`; the services were `spikes/s3/svc-go/` and `spikes/s3/svc-py/`, now under the tag `archive/spike-s3`.

## Context

Every service checks its own tokens (plan, decisions table), in Rust, Go, TypeScript or Python, and agents will write some of them. A service that gets one check wrong lets anyone in, and the gateway can't catch it. S3 showed that the token libraries differ in ways that matter. Two of the three it used handle an unknown key ID badly by default: one never re-fetches the keys, so a key rotation breaks it, and one re-fetches on every request, with no limit. This ADR is the list every service follows, and the tests every service must pass.

## Decision

**Every service:**

1. **Accepts only `Authorization: Bearer <token>`.** No token: 401.
2. **Checks the signature against the issuer's published keys, allowing RS256 only.** An allow-list of algorithms, so `alg: none` and HS256 keyed with the public key both fail.
3. **Requires `iss`** to equal its configured issuer.
4. **Requires its own audience in `aud`,** which may be a string or an array.
5. **Requires `exp`,** with a leeway of at most 30 s. S3 used 5.
6. **Requires `namuroh_uid` to be a UUID,** or answers 401. It identifies the user by `namuroh_uid` alone.
7. **Requires its own group in `groups`,** or answers 403.
8. **Reads no other claims** (ADR 0005).
9. **Handles keys like this:**
   - caches them, and refreshes them on a timer, every 15 minutes or less;
   - on an unknown key ID, refreshes at most once a minute, counted apart from the timer's refreshes;
   - never makes a request wait long for a refresh, so a rate-limited one fails fast.
10. **Takes its issuer, key URL, audience and group from configuration.**
11. **Is reachable only through the gateway,** on the network. Tokens alone don't keep direct callers out: a valid token straight from Keycloak passes every check above. Only the gateway's client can get tokens with service audiences, and test clients never go in a real realm.
12. **Logs why it refused a request, never the token itself.**

**Check the key library before trusting it.** In S3:

| Library | Unknown key ID by default | Use |
|---|---|---|
| Go: golang-jwt v5 with keyfunc v3 | Refreshes once per 5 minutes, waiting up to a minute | Yes, with the limit and the wait set explicitly (S3: `jwkset.HTTPClientOptions`) |
| Python: PyJWT 2.15.1 | `PyJWKClient` refreshes on every unknown key ID, with no limit | PyJWT yes, for the signature and claims: `jwt.decode` with `algorithms=["RS256"]`, `issuer`, `audience`, `require=["exp", "iss", "aud"]` and a leeway of 5 s, each key handed over as the RSA key itself (`PyJWK(…, algorithm="RS256").key`). Its key client no. A small key cache of the service's own, like TypeScript's and Rust's (revision 2026-12-22, #201) |
| Rust: `openidconnect` 4.1 (the gateway's ID tokens) | Never refreshes | The gateway re-fetches itself (ADR 0006). Not for services |
| Rust: jsonwebtoken 12.0.0 (`rust_crypto`), the gateway's library for logout tokens | Fetches no keys: it verifies against a `JwkSet` it's given | Yes, for the signature and claims (`decode` with a `Validation`: RS256 only, `iss`, `aud`, required `exp`, `iss` and `aud`, leeway 5 s, `nbf` checked), with a small key cache of our own, like Python's and TypeScript's |
| TypeScript: jose 6.3.1 | `createRemoteJWKSet` waits 30 s from the last fetch of any kind before refetching for an unknown key ID, and refreshes only on requests. Once its cache is past its age (10 minutes), every request waits for a refetch, up to 5 s, and is refused while the issuer is down | jose yes (`jwtVerify`, `createLocalJWKSet`); its remote key set no. Use a small cache, like Python's |

**Every service passes the same tests** before it ships. These are S3's direct-call checks, run against the service:
- no token;
- four forgeries: another key under the real key ID, `alg: none`, HS256 with the public key, and a changed payload;
- an expired token;
- another issuer's token;
- no `namuroh_uid`;
- the wrong group;
- another service's token;
- a token under a new signing key after a rotation.

**They are the conformance suite** (`tools/conformance/`, revision 2026-12-13, #37). It runs each service black box, as it ships, against a stand-in issuer, and CI runs it against every service. It takes the operations from the service's contract, so every check runs at every operation. Beyond S3's list it checks:
- no `exp`, no `iss` and no `aud`; a `namuroh_uid` that isn't a UUID, or is in capitals; no `groups` (403);
- another issuer's token signed with the real key, so the issuer check itself is what refuses it (S3's failed at the key lookup);
- what must be accepted: the audience in an array, claims the service doesn't read, the scheme in lower case;
- `WWW-Authenticate: Bearer` on every 401, and the contract's error shape on every refusal;
- item 12: afterward, the service's log must hold none of the tokens sent.

Items 8, 10 and 11 are outside a black-box test.

**Rotating the signing key**, an operation for Phase 1:
1. Add the new key as passive, so Keycloak publishes it without signing with it.
2. Wait longer than the services' timer, 15 minutes.
3. Make it active.
4. Disable the old key a day after the switch, and delete it a week later. Refresh tokens use the realm's HMAC key, so sessions survive.

A junk key ID can use up a service's refresh allowance just before a rotation; S3 measured a 9.7 s delay with a 10 s limit. This order keeps that from mattering. Keycloak publishes passive keys (tested 2026-12-16, #40): a provider with `active` off and `enabled` on appears in the published keys and signs nothing. The runbook is in `deploy/README.md`, "Rotating Keycloak's signing key".

## Evidence

S3, locally, from an empty database. A (Go) and B (Python) answered:
- no token, all four forgeries and an expired token: 401 at both;
- a token without `namuroh_uid`, and one from another realm: 401 at A. These weren't tried at B;
- a user outside C's group: 403 at C;
- A's per-service token at B: 401;
- after a rotation, both accepted the new key with no restart.

Key rotation (#40, 2026-12-16, local stack): a token signed before the switch passed at whoami while its key was passive; after the key was disabled, whoami refused it at its next 15-minute refresh.

**TypeScript** (spike `spikes/ts-service`, 2026-12-17, local stack): jose's remote key set, with its defaults, refused a key published just after a fetch until 30 s had passed, and fetched nothing for 50 unknown key IDs. With its cache past its age, each of 5 requests while the issuer was down fetched again and was refused, valid tokens included; with the issuer slow, a request waited 5,001 ms. The spike's own cache (a timer every 15 minutes; on an unknown key ID, a refresh at most once a minute, counted apart, waiting at most 2 s) passed the conformance suite, 85 of 85, the rotation included, with none of the 74 tokens in its log. Real tokens from Keycloak 26.8.2, exchanged for whoami's audience: accepted; carol's, outside the group: 403; one exchanged for `account`: 401.

**Rust** (spike `spikes/quakes`, 2026-12-18, Oracle Free): jsonwebtoken 12 with its own key cache (fetched at start, every 15 minutes on a timer keeping the old keys on a failure; on an unknown key ID a refresh at most once a minute, counted apart, waiting at most 2 s) passed the conformance suite's token checks at both secured operations: 34 refusals with 401 and `WWW-Authenticate: Bearer`, 4 with 403, 8 acceptances and the key rotation, with none of the suite's tokens in its log. Its unit tests against a key server that counts fetches: 50 unknown key IDs, 1 fetch; a key published right after a fetch, accepted at once; the issuer down, known keys still accepted with no fetch per request; the issuer slow (5 s), the request refused after 2.0 s, and the next unknown key ID within the minute refused at once. With the local stack's Keycloak, a user's token exchanged for an audience was accepted at both operations, and one exchanged for another audience (`account`) was refused with 401, a user in no group with 403 (`keycloak-check.sh`, 9 of 9).

Two checks jsonwebtoken leaves to the caller, done in the service: `namuroh_uid` as a lowercase UUID, and the group in `groups`. jsonwebtoken refuses `alg: none` while reading the header, and HS256 with `InvalidAlgorithm` before it tries the key.

**Python** (spike `spikes/py-service`, 2026-12-20, Oracle Free): PyJWT 2.15.1 with a key cache of the spike's own:
- the keys fetched at start, then every 15 minutes on a timer, which keeps the old keys when a fetch fails;
- on an unknown key ID, a refresh at most once a minute, counted apart from the timer's, which a request waits for at most 2 s. It runs on a thread, so the event loop never waits on the issuer.

It passed the conformance suite's 47 token checks in each HTTP candidate, with none of the suite's 68 tokens in either log. Its offline checks, against a key server that counts fetches, passed 7 of 7:
- a known key: accepted, with 1 fetch, at start;
- a key published just after the start's fetch: accepted at once (2–7 ms), with 1 fetch;
- 50 unknown key IDs: 1 fetch;
- the issuer down: known keys still accepted, with no fetch per request;
- the timer's fetch failing: the old keys kept;
- the issuer slow (5 s): refused at 2.00 s;
- another unknown key ID within the minute: refused in 0.1 ms, with no fetch.

Two checks PyJWT leaves to the caller are done in the helper package: `namuroh_uid` as a lowercase UUID, and the group in `groups`.

*Not repeated:* the TypeScript spike's `keycloak-check.sh`, with real tokens from Keycloak through the gateway's exchange. It runs with the lottery's first secured operation.

The other realm's token failed at the key lookup, before the issuer check, since that realm signs with other keys. The issuer check still matters if a service's key URL is set wrong.

**The conformance suite against whoami** (Go, #37, 2026-12-13, Oracle Free): every check passed, 85 in all, and the log held none of the 74 tokens sent. Broken on purpose, whoami failed the suite each time: without its group check (6 failures, the 403s), and logging the `Authorization` header (the log check).

## Consequences

- One checklist and one test set for every language, so a new service is checked the same way, whoever writes it.
- Python and TypeScript services carry a small key cache of their own, as S3's B does.
- Rust services carry the same small key cache, about 100 lines with jsonwebtoken (the quakes spike's `src/token.rs`, under the tag `archive/spike-quakes`). It moves to `libs/rust/` when a second Rust service (the blog) needs it.
- Python's key cache is in its helper package (ADR 0008), shared by the lottery calculator and accounts (revision 2026-12-22, #201).
- **PyJWT had 21 advisories published in the past year,** all fixed by 2.14.0. Most are in `PyJWK`'s key handling, `PyJWKClient` and HMAC keys, which the check doesn't use. Some are in `jwt.decode` itself: a deeply nested header's `RecursionError`, and unknown `crit` headers. It's kept current by the monthly pip group (ADR 0016), and a security update doesn't wait for the month.

## Open, for Phase 1

- Package S3's direct-call checks as a test every service runs in CI, every check at every service. *Done (revision 2026-12-13):* the conformance suite (#37).
- A small helper package per language, shared by its services, holding the token check (items 1–10 and 12; item 11 is the network), so it's written once per language (ADR 0008). *Go's is built* (#38), inside whoami until a second Go service needs it (ADR 0012).
- Paths with parameters (`/notes/{id}`) in the conformance suite: it needs example values for them, and stops with a message until it has them.
- Choose and check the Rust and TypeScript token libraries. *TypeScript's is done (revision 2026-12-17, #39):* jose 6.3.1. *Rust's is done (revision 2026-12-19, #39):* jsonwebtoken 12.0.0 with a key cache of its own. *Python's is checked as a server (revision 2026-12-22, #201):* PyJWT 2.15.1 with a key cache of its own.
- Confirm that Keycloak publishes passive keys, and write the rotation down as a runbook. *Done (2026-12-16, #40):* confirmed locally on Keycloak 26.8.2, and the runbook is in `deploy/README.md`.
