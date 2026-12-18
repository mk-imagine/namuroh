# conformance

The one conformance suite every service passes in CI (#37), whatever its language: ADR 0007's token checks and ADR 0008's body checks, run black box over HTTP against the service as it ships.

```sh
tools/conformance/run.sh whoami                # the whole suite
tools/conformance/run.sh whoami -k rotation    # extra arguments go to pytest
```

`run.sh` starts its own Compose project: Oracle Free with the repository's migrations applied, a stand-in issuer, and the service, configured to trust that issuer instead of Keycloak (`services/<name>.yaml`). It removes everything afterward and needs only Docker.

## What it checks

The checks come from the service's contract (`contracts/<name>/`), so a new operation is checked without new tests. Every operation the contract secures gets:

- **401, with `WWW-Authenticate: Bearer` and the contract's error shape** (ADR 0007, items 1–6): no header; another scheme; an empty or malformed token; the four forgeries (another key under the real key ID, `alg: none`, HS256 keyed with the public key, a changed payload with the signature kept); an expired token, past the 30 s most leeway allowed; no `exp`; another issuer, signed with the real key, so the issuer check itself is what refuses it; no `iss`; another service's audience; no `aud`; no `namuroh_uid`, one that isn't a UUID, and one in capitals.
- **403** for a valid token outside the service's group, or with no groups (item 7).
- **Accepted:** the audience in an array, claims the service doesn't read, and the scheme in lower case.
- **A key rotation** (item 9): a token under a key the issuer has only just published is accepted, with no restart. It is the suite's only unknown key ID, since a service may refresh for one only once a minute.
- **The response matches the contract,** for a new user with no data. This catches an empty list sent as `null` instead of `[]`.

Every public operation (`security: []`) gets:
- **An answer with no token,** 2xx and matching the contract.

A path parameter (`/published/{slug}`) takes its value from the parameter's `example` (or its schema's `examples`), and must have one. Every operation with one gets, with a valid token if it's secured:
- **400 with the error shape,** if the operation lists 400, for each value that breaks the parameter's schema by one rule: its pattern, its length limits, and each value of a `not: {enum}` (reserved words).
- **404 with the error shape,** if it lists 404, for a valid value that names nothing.

Every conditional write, an operation that takes `If-Match` (RFC 9110, section 13), gets, with a valid token on its example path, made to exist first, each when it lists the status:
- **412** for a stale `If-Match`, and with `If-None-Match: *` if it takes that;
- **428** with no condition;
- and after each, the same version (`ETag`): a refused write changed nothing.

To call a conditional write that should go ahead, the suite reads the page's `ETag` with the GET on the same path, which the contract must have, and sends it as `If-Match`; when the GET finds nothing, it sends `If-None-Match: *`. A DELETE on its example path is preceded by the PUT on that path with a valid body, so each call has something to delete. A status the contract gives no body, such as 204, must come with none.

Every operation that takes a body gets, with a valid token (ADR 0008):
- **400 with the error shape** for `null`, an array, a string, each required field missing or `null`, each field of the wrong type, and each length or range limit broken by one; also for a body that isn't JSON, two JSON values, and an empty body.
- **Accepted:** a valid body with a field the service doesn't know, since schemas stay open.

Afterward, `run.sh` checks that the service's log holds none of the tokens the suite sent (item 12).

**What it can't show.** A contract whose types refuse `null` by chance can't show that the service refuses it on purpose. whoami's `NewNote` is one: the generated decoder turns `null` into an empty `text`, which `minLength` refuses. A whoami that lets `null` through still passes; its own unit tests check `DecodeJSON`. Item 8 (no other claims read), item 10 (configuration) and item 11 (reachable only through the gateway) are outside a black-box test.

## Adding a service

Add `services/<name>.yaml`, which runs the service against the stand-in issuer (`TOKEN_ISSUER`, its keys at `http://issuer:9000/keys`, the service's audience and group), and a step in CI's `conformance` job. Give each path parameter an `example` that names something the service has when the suite runs, such as a seeded row; the suite stops with a message when one has none.

## Mutation checks, 2026-12-13

Against whoami, each change made the suite fail as it should:

| Broken on purpose | Result |
|---|---|
| An empty list sent as `null` | 5 failures: every success of `GET /notes` breaks the contract |
| The `Authorization` header logged | The log check failed |
| The group check removed | 6 failures, the 403 checks |
| `null` bodies let through | **Not caught,** for the reason above |

## Dependencies

`requirements.txt` is pinned with hashes, generated from `requirements.in`:

```sh
docker run --rm -v "$PWD/tools/conformance:/w" -w /w python:3.14-slim-trixie sh -c 'pip install -q pip-tools &&
  pip-compile -q --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url -o requirements.txt requirements.in'
```
