# conformance

The one conformance suite every service passes in CI (#37), whatever its language: ADR 0007's token checks and ADR 0008's body, path and query parameter checks, run black box over HTTP against the service as it ships.

```sh
tools/conformance/run.sh whoami                # the whole suite
tools/conformance/run.sh whoami -k rotation    # extra arguments go to pytest
```

`run.sh` starts its own Compose project: Oracle Free with the repository's migrations applied, a stand-in issuer, and the service, configured to trust that issuer instead of Keycloak (`services/<name>.yaml`). It removes everything afterward and needs only Docker.

## What it checks

The checks come from the service's contract (`contracts/<name>/`), so a new operation is checked without new tests.

Every answer is checked against the contract's response for its status, as OpenAPI 3.1 picks it: the status's own (`404`), else its range's (`4XX`), else `default`'s, which covers every status the others don't (#218). A 2xx with none of them fails; an error status the contract has none for is checked only by the test that expects it. A check below that runs "if the operation lists" a status needs that status listed by number: a range or `default` doesn't say which status the service sends.

Every operation the contract secures gets:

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

A query parameter (`/recent?min_magnitude=4.5`) also takes its value from its `example` (or its schema's `examples`). Every operation with one gets, with a valid token if it's secured:
- **Accepted, matching the contract:** each parameter's example alone; all of them together, with a parameter the operation doesn't declare, which is ignored as unknown fields are; and each bound of a number or integer, since `minimum` and `maximum` are inclusive.
- **400 with the error shape,** if the operation lists 400, for each value that breaks a parameter's schema by one rule: for a number or integer, not a number, not an integer (for an integer), and just past each bound (by one for an integer, by the nearest double for a number); for a string, its length limits, a `pattern` broken by a character outside it, and for `format: date-time`, not a date-time, a date with no time, and a time with no offset (RFC 3339 requires one); and each parameter given twice.

An optional query parameter with no example is left unchecked, and its skip says so; add an example to check it. The suite sends query parameters only in these checks, so a required one isn't sent elsewhere: no contract has one yet.

Every operation that takes a body gets, with a valid token (ADR 0008):
- **400 with the error shape** for `null`, an array, a string, each required field missing or `null`, each field of the wrong type, and each length or range limit broken by one, or, for a `type: number`, by the nearest double past it (`math.nextafter`), so `<` written for `<=` fails; also for a body that isn't JSON, two JSON values, and an empty body.
- **Accepted:** a valid body with a field the service doesn't know, since schemas stay open. A valid body's numbers are their minimums, when they have one, so inclusive bounds are tried.

Afterward, `run.sh` checks that the service's log holds none of the tokens the suite sent (item 12).

**What it can't show.** A contract whose types refuse `null` by chance can't show that the service refuses it on purpose. whoami's `NewNote` is one: the generated decoder turns `null` into an empty `text`, which `minLength` refuses. A whoami that lets `null` through still passes; its own unit tests check `DecodeJSON`. Item 8 (no other claims read), item 10 (configuration) and item 11 (reachable only through the gateway) are outside a black-box test.

## Adding a service

Add `services/<name>.yaml`, which runs the service against the stand-in issuer (`TOKEN_ISSUER`, its keys at `http://issuer:9000/keys`, the service's audience and group), and a step in CI's `conformance` job. Give each path parameter an `example` that names something the service has when the suite runs, such as a seeded row; the suite stops with a message when one has none. Give each query parameter an example too.

`run.sh` starts the issuer for every service, so a service with no secured operation still has one in its file: quake watch's (`services/quakes.yaml`) is public, checks no token, and is configured with none. It fetches compose.yaml's `quakes-feed`, the local stand-in for USGS's feed, never USGS.

## Mutation checks, 2026-12-13

Against whoami, each change made the suite fail as it should:

| Broken on purpose | Result |
|---|---|
| An empty list sent as `null` | 5 failures: every success of `GET /notes` breaks the contract |
| The `Authorization` header logged | The log check failed |
| The group check removed | 6 failures, the 403 checks |
| `null` bodies let through | **Not caught,** for the reason above |

## The suite's own tests

```sh
tools/conformance/test.sh
```

How the suite reads an operation's responses and checks an answer against them (#218), offline in the suite's image, against `tests/fixture/`, a contract made for them that uses a status, a range and `default`; no service runs. CI runs it first in the `conformance` job.

Broken on purpose, 2026-12-20: with the suite's reading of responses as it was (`int()` on every key), the tests stopped at collection with `ValueError: invalid literal for int() with base 10: '4XX'`, the crash #218 reports; with `default` dropped from the lookup, 7 of 37 failed.

## Dependencies

`requirements.txt` is pinned with hashes, generated from `requirements.in`:

```sh
docker run --rm -v "$PWD/tools/conformance:/w" -w /w python:3.14-slim-trixie sh -c 'pip install -q pip-tools &&
  pip-compile -q --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url -o requirements.txt requirements.in'
```
