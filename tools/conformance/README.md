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
- **400 with the error shape,** if the operation lists 400, for each value that breaks the parameter's schema by one rule: its pattern, its length limits, and each value of a `not: {enum}` (reserved words); and its example with a final newline (`%0A`), against a pattern (below).
- **404 with the error shape,** if it lists 404, for a valid value that names nothing.

Every conditional write, an operation that takes `If-Match` (RFC 9110, section 13), gets, with a valid token on its example path, made to exist first, each when it lists the status:
- **412** for a stale `If-Match`, and with `If-None-Match: *` if it takes that;
- **428** with no condition;
- and after each, the same version (`ETag`): a refused write changed nothing.

To call a conditional write that should go ahead, the suite reads the page's `ETag` with the GET on the same path, which the contract must have, and sends it as `If-Match`; when the GET finds nothing, it sends `If-None-Match: *`. A DELETE on its example path is preceded by the PUT on that path with a valid body, so each call has something to delete. A status the contract gives no body, such as 204, must come with none.

A query parameter (`/recent?min_magnitude=4.5`) also takes its value from its `example` (or its schema's `examples`). Every operation with one gets, with a valid token if it's secured:
- **Accepted, matching the contract:** each parameter's example alone, beside the required ones; all of them together, with a parameter the operation doesn't declare, which is ignored as unknown fields are; each bound of a number or integer, since `minimum` and `maximum` are inclusive; and an integer's example written with a zero fraction (`limit=100.0`), which JSON Schema counts an integer.
- **400 with the error shape,** if the operation lists 400, for each value that breaks a parameter's schema by one rule: for a number or integer, not a number, `NaN`, its value spelled as JSON doesn't write a number (below), not an integer (for an integer), and just past each bound (by one for an integer, by the nearest double for a number); for a string, its length limits, a `pattern` broken by a character outside it, its example with a final newline against a pattern (below), for `format: date-time`, not a date-time, a date with no time, and a time with no offset (RFC 3339 requires one), and for `format: date`, a day no month has (`2026-02-30`), a date with a time, and slashes for hyphens; for an `enum`, a value outside it, the example in the other case where that is one; each parameter given twice; each required one left out; and two in the wrong order (below).

An optional query parameter with no example is left unchecked, and its skip says so; add an example to check it. An enum's other values aren't sent: a valid one may still be refused for a reason the schema can't give, as the lottery refuses an option its game doesn't have (ADR 0025, section 4).

**A required query parameter is on every request to its operation,** with its example (ADR 0008, revised 2026-12-28): the read with no token, the token checks, bodies, paths, conditional writes, and the checks of every other parameter, so each still breaks one rule alone. `conftest.py`'s `url()` adds it, where every request gets its address; the one check without it leaves it out on purpose. A required one with no example stops the suite, with a message that says to add one.

**One query parameter at most another** (ADR 0008, revised 2026-12-28): an operation in `openapi.yaml` may carry `x-namuroh-at-most`, a map from a query parameter to the one it may not exceed, such as `{ cash: jackpot }`. For each pair:
- **Accepted:** each bound of either, with a value of the other that keeps the order: its example, or the nearest value that does, which is the same number when its range has it, so `<` written for `<=` fails. Every check of one of the two sends the other in the same way, except its example alone.
- **400 with the error shape:** the two in the wrong order, each valid by itself and just past the other. The order holds for the values in effect, so when the contract gives an optional one a `default` in its schema, the other is also sent alone, just past that default (ADR 0025, section 4).

The suite stops, saying what is wrong, when it can't check a map: the operation doesn't list 400; a name isn't one of its query parameters, isn't a number or an integer, or has no example; the pairs go in a circle; or the contract's own examples, defaults or ranges break one.

A value past a bound the two share (`cash` over its maximum, when that is also `jackpot`'s) breaks both rules whatever goes with it, so its 400 can't say which one the service checked; no request could.

Every operation that takes a body gets, with a valid token (ADR 0008):
- **400 with the error shape** for `null`, an array, a string, each required field missing or `null`, each field of the wrong type, and each length or range limit broken by one, or, for a `type: number`, by the nearest double past it (`math.nextafter`), so `<` written for `<=` fails; `NaN` for each number or integer, which JSON doesn't have; a valid value with a final newline for each string with a pattern (below); also for a body that isn't JSON, two JSON values, and an empty body.
- **Accepted:** a valid body with a field the service doesn't know, since schemas stay open; and each integer written with a zero fraction (`1.0`). A valid body's numbers are their minimums, when they have one, so inclusive bounds are tried. A string with a pattern is its schema's first example, which it must have.
- **A write sent chunked,** as the gateway sends every write (`reqwest::Body::wrap_stream`, `services/gateway/src/web.rs`): a valid body with `Transfer-Encoding: chunked` and no `Content-Length`, in two chunks, answered with the same status as the same body sent whole. A first write, sent whole, makes what the path names exist, so the two compared find the same.

**Four checks from the Python spike** (ADR 0008, revised 2026-12-22, #201), each of which one of its Python readers got wrong while the suite passed it: a write sent chunked (`http.server` reads no chunked body); a final newline; `5.0` for an integer; and `NaN` (`json.loads` takes it). A final newline is sent wherever a string has a pattern that refuses it: Python's `re`, its `jsonschema` package, the suite's own validator, and Oracle's `regexp_like` let `$` match before a final newline, but ECMA-262, which the contract means, doesn't. So the suite reads the pattern as ECMA-262 to build this check (`ecma_search`, `$` read as `\Z`), and sends the case only when that refuses it. Against today's contracts, whoami gets the chunked write; pages, the chunked write and a final newline on each path's slug (its query's `after` has no example); quake watch, `NaN` for each query number, `limit=100.0` and a final newline on `cursor`; the lottery calculator, `NaN` and a zero fraction on its query numbers, and a final newline on a game's ID. No contract has an integer, a number or a pattern in a body yet, so those cases are checked in the suite's own tests (`tests/test_values.py`). The lottery calculator's queries are the only ones with a date, an enum, a required parameter or a pair; the suite's own tests check those against a stand-in too (below).

**A query number spelled as JSON doesn't write one** (ADR 0008, revised 2026-12-23): a number or integer query parameter is sent with a plus sign (`+4.5`, quoted `%2B4.5`), a leading zero (`04.5`), no digit after the point (`4.`) and none before it (`.5`), each expecting 400. Rust's `parse::<f64>()`, Python's `float()` and JavaScript's `Number()` read them all, but every service reads a query number by the JSON grammar, as a body's. Each is sent only when its lenient reading is a valid value, so only the grammar can refuse it: `.5` is never sent for an integer. Against today's contracts, quake watch and the lottery calculator have numbers in a query.

Afterward, `run.sh` checks that the service's log holds none of the tokens the suite sent (item 12).

**What it can't show.** A contract whose types refuse `null` by chance can't show that the service refuses it on purpose. whoami's `NewNote` is one: the generated decoder turns `null` into an empty `text`, which `minLength` refuses. A whoami that lets `null` through still passes; its own unit tests check `DecodeJSON`. Item 8 (no other claims read), item 10 (configuration) and item 11 (reachable only through the gateway) are outside a black-box test.

## Adding a service

Add `services/<name>.yaml`, which runs the service against the stand-in issuer (`TOKEN_ISSUER`, its keys at `http://issuer:9000/keys`, the service's audience and group), and a step in CI's `conformance` job. Give each path parameter an `example` that names something the service has when the suite runs, such as a seeded row; the suite stops with a message when one has none. Give each query parameter an example too, one that holds with the others' and, in a pair, with the other's default; a required one must have it. Give an optional one in a pair its `default` in the schema, if it has one, so the suite checks the order against it.

`run.sh` starts the issuer for every service, so a service with no secured operation still has one in its file: quake watch's (`services/quakes.yaml`) is public, checks no token, and is configured with none. It fetches compose.yaml's `quakes-feed`, the local stand-in for USGS's feed, through its egress proxy, never USGS. The lottery calculator's (`services/lottery.yaml`) is the same: it answers from the rules the migrations enter, and its job reads `lottery-feed`, a stand-in too.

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

Offline, in the suite's image, against `tests/fixture/`, a contract made for them. CI runs them first in the `conformance` job.
- **`test_contract_responses.py`:** how the suite reads an operation's responses, a status, a range and `default`, and checks an answer against them (#218).
- **`test_values.py`:** the values the checks above send, and the contracts the suite refuses (#201).
- **`test_service.py`:** the suite itself, run against `service.py`, a stand-in for the fixture's service whose rules are written by hand (#201). With nothing wrong it passes the query and path checks; with each of nine faults, exactly the checks that name the fault fail:

| The stand-in's fault | What fails |
|---|---|
| A missing required parameter ignored | "no `<name>`", on each operation that requires one |
| The order ignored | The wrong order, and each value past the other's default |
| The order checked only between the values sent, not against a default | Each value past the other's default |
| An equal value refused (`<` for `<=`) | The four bounds that go with an equal |
| A date checked by its pattern alone | `2026-02-30` |
| A date cut from a date and time | A date with a time |
| A date with any separator | Slashes for hyphens |
| An enum ignored, or read in any case | The value outside it |

Then the whole suite runs against it, and every request to an operation with a required query parameter must carry it, save the one that leaves it out.

Broken on purpose, 2026-12-20: with the suite's reading of responses as it was (`int()` on every key), the tests stopped at collection with `ValueError: invalid literal for int() with base 10: '4XX'`, the crash #218 reports; with `default` dropped from the lookup, 7 of 37 failed.

## Dependencies

`requirements.txt` is pinned with hashes, generated from `requirements.in`:

```sh
docker run --rm -v "$PWD/tools/conformance:/w" -w /w python:3.14-slim-trixie sh -c 'pip install -q pip-tools &&
  pip-compile -q --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url -o requirements.txt requirements.in'
```
