# ADR 0008: Contract format and generated types

**Status:** Accepted (2026-12-11). Proposed 2026-12-10. **Revised 2026-12-12:** Go's settings add `--capitalization` (#46), and every image a generator runs in is pinned by digest, which the contracts check enforces (#41). **Revised 2026-12-13** (proposed and accepted the same day): the conformance suite and Go's helper package are built (#37, #38), and exhaustruct's command needs a workaround (#88). **Revised 2026-12-17** (proposed and accepted the same day): TypeScript as a server, and its runtime validator (#44, #48). **Revised 2026-12-19** (proposed 2026-12-18, accepted 2026-12-19): Rust as a server, and its request checks (#44). **Revised again 2026-12-19** (proposed and accepted the same day): TypeScript's checks at a trust boundary, rule 3 widened to paths, queries and outside data, the renderer's check, lone surrogates refused, integers within 2^53 − 1 (rule 6), and every contract compiled by Ajv in the contracts check (#48). **Revised 2026-12-22** (proposed 2026-12-20, accepted 2026-12-22): typify 0.11.0, whose generated code adds a second runtime crate, `json-serde`, from typify's own authors; and Rust's request check on `jsonschema` 0.66 (#248, #246). **Revised again 2026-12-22** (proposed 2026-12-20, accepted 2026-12-22): Python as a server, its request checks (rule 7) and type check (rule 8), its helper package, and four checks added to the conformance suite: a write sent chunked, a pattern's value with a final newline, an integer written `5.0` and `NaN`; and an integer written `5.0` accepted in every language (#201). **Revised 2026-12-23** (proposed and accepted the same day): Rust reads a query number by the JSON grammar, as it reads an integer (rule 4), and the conformance suite sends a query number spelled as JSON doesn't write one; the 2026-12-22 revision's checks as built, its `5.0` consequence as measured, and the move of the number and query checks marked done (#201). **Revised 2026-12-28** (proposed and accepted the same day): an operation may declare that one query parameter may not exceed another (`x-namuroh-at-most`), and the conformance suite sends a required query parameter on every call to its operation and checks each declared order; Python's token check, and PyJWT with it, arrive with the lottery's slice 4, the first slice that checks a token; and `no-new-privileges` marked done, through `x-locked` (#201, #251). **Revised 2026-12-29** (proposed and accepted the same day): `mypy --strict` run on the spike's code (#201). **Revised 2026-12-31** (proposed and accepted the same day): Python's generator writes an enum's default as its member (#201).
**Spike (#48):** ts-validator. Results in `spikes/ts-validator/README.md` and its `results/`. Its code is under the tag `archive/spike-ts-validator`.
**Spike:** S4. Results in `spikes/s4/README.md`. Its code, `rust/gen/` and `check-generated.sh` included, is under the tag `archive/spike-s4`.

## Context

In v1, a field change meant editing four layers by hand, a Go struct and a TypeScript type among them (plan, "Why Phase 0 exists"). The plan proposes contract files instead, generating types only, at build time, and adding nothing at runtime ("Proposed stack"). S4 tested this with v1's leaf manifest and heartbeat, a Go service, and callers in Rust, TypeScript and Python. Its pass criterion: no generator adds a runtime dependency beyond a JSON library.

## Decision

**The format.**
- The shared shapes are JSON Schema 2020-12, in one file, each under `$defs`.
- OpenAPI 3.1 describes the endpoints, and points at those shapes by `$ref` (`contract.json#/$defs/Manifest`). OpenAPI 3.1's schemas are JSON Schema 2020-12, so the two agree.
- JSON Schema is the source, not OpenAPI, because every language has a generator for it that emits types only. Rust has none for OpenAPI: progenitor generates a whole client, on reqwest.
- Only types are generated. Each service writes its own HTTP code against them.
- CI validates both files, `openapi.yaml` with openapi-spec-validator and `contract.json` against the 2020-12 meta-schema. This also catches a `$ref` to a shape that doesn't exist. CI comes in Phase 1; in S4, `run.sh` ran these checks locally.
- **The contracts check also compiles every `contract.json` with Ajv in strict mode,** at the TypeScript services' version and settings (`tools/contracts/ajv/`, a Node image beside the Python validator's, in the same step; #48). A schema the Python validator accepts but Ajv refuses, such as an unknown format or a `prefixItems` tuple without `maxItems`, fails in CI rather than at a TypeScript service's start. A feed schema kept beside a TypeScript service is compiled by that service's unit tests.
- **One query parameter at most another:** an operation in `openapi.yaml` may carry `x-namuroh-at-most`, a map from a query parameter to the one it may not exceed, such as `{cash: jackpot}` (revision 2026-12-28, #201). A schema can't compare two parameters, so the service checks the order itself and answers 400 with the error shape; the map tells the conformance suite to check it (below). OpenAPI allows `x-` fields on an operation.

**One generator per language:**

| Language | Generator | Settings |
|---|---|---|
| Go | go-jsonschema 0.24.1 | `--package contract --tags json`, and `--capitalization` for `API`, `ID`, `UID` and `URL` |
| Rust | typify 0.11.0 (revision 2026-12-22; 0.10.2 before), through the program in `rust/gen/` | `uuid`, `date-time`, `date` and `uri` strings become `String` |
| TypeScript | json-schema-to-typescript 16.0.0 | `--additionalProperties false`, `--unreachableDefinitions` |
| Python | datamodel-code-generator 0.111.0 | Emits `msgspec.Struct`: `--output-model-type msgspec.Struct --target-python-version 3.14 --use-standard-collections --use-union-operator --set-default-enum-member --disable-timestamp`. 3.14 is the generator's newest target; the services run 3.15. `--set-default-enum-member` writes an enum's default as its member, such as `Filing.single`: the text `'single'` in its place fails `mypy --strict` (revision 2026-12-31, #201) |

- `rust/gen/` is `cargo typify`'s own code, about 40 lines, with that mapping added. `cargo typify` would add `uuid` and `chrono` at runtime, and its command line can't change that.
- Go's `--capitalization` makes fields read `ID` and `NamurohUID`, not `Id` and `NamurohUid`. It matches whole words only, and not plurals: `ids` stays `Ids`.
- TypeScript's `--additionalProperties false` closes the shapes' generated interfaces, so a typo in an object literal fails the type check. It changes the TypeScript types, not the schemas. `--unreachableDefinitions` generates the `$defs`, which the root schema doesn't refer to.
- **Generation runs at build time, in Docker.** Each Dockerfile's `gen` stage generates the types, and its `build` stage compiles or type-checks against them.
- **Each generator's whole toolchain is locked,** because formatters shape the output: prettier, black and isort, and rustfmt. The locks are an npm lockfile, frozen pip requirements, the generator's `Cargo.lock`, rustfmt from the pinned Rust image, and `go install …@version`.
- **Every image a generator runs in is pinned by digest,** as ADR 0004 pins Keycloak, since the formatters come from them and a re-pushed tag could change the generated code. The contracts check fails on an image pinned by tag alone.

**TypeScript as a server** (revision 2026-12-17, #44): Node's own `node:http`, no framework. Node runs the `.ts` files directly; `tsc` only checks them, in the build. The runtime dependencies are the validator (Ajv and ajv-formats), the token library (ADR 0007) and the driver (ADR 0002). The validator is a deliberate exception to S4's criterion: it is the one way TypeScript checks what it receives, and it reads the contract rather than generated code. The renderer (`services/app/render/`) carries it too, for the check before a public file is written (rule 3). The browser app doesn't.

**Rust as a server** (revision 2026-12-19, #44): axum 0.8, the gateway's framework. The types come from typify, with the settings above unchanged. **Every request body and every query is checked against `contract.json` at runtime** with the `jsonschema` crate (0.66 since 2026-12-22, 0.37 before; no default features, so it fetches no remote `$ref`s), compiled once at start, before serde gives it a generated type. As in TypeScript, the schema is the check and can't drift from the contract; the generated types are the shape. typify's types alone are not enough: they check string lengths and patterns (as newtypes), but not number ranges, so `{"latitude": 1000}` decodes into a valid `NewPlace`.

**Python as a server** (revision 2026-12-22, #201): **Starlette 1.11 on uvicorn 0.58** (HTTP parsed by h11 0.16), asyncio, with async handlers and python-oracledb's asyncio pool (ADR 0010). The types come from datamodel-code-generator, with the settings above. As in TypeScript and Rust, the schema is the check (rule 7) and the generated Structs are the shape. Alone, the Structs got 3 of 36 hostile bodies wrong: they refused an integer written `5.0` or `1e0`, and accepted `"game-a\n"` against `^[a-z0-9-]{1,32}$`.
- **The runtime dependencies:**
  - the HTTP layer: Starlette and uvicorn, with h11, anyio, idna and click;
  - the validator, jsonschema-rs, and msgspec;
  - the token library, PyJWT with cryptography (ADR 0007). PyJWT arrives with the token check, in the lottery's slice 4 (revision 2026-12-28, #201). cryptography is there from slice 1, as the driver's own dependency (`cryptography` via `oracledb` in `tools/migrate/requirements.txt`);
  - the driver (ADR 0002).

  That's 14 distributions, 49.2 MB, as the spike measured them; 13 until PyJWT arrives. The validator is a deliberate exception to S4's criterion, as Ajv is for TypeScript: it reads the contract rather than generated code, and the generated Structs still need msgspec alone.
- **Why uvicorn, not Python's own `http.server`:**
  - The gateway streams every request body to a service (`reqwest::Body::wrap_stream`, `services/gateway/src/web.rs`), so every write through it arrives with `Transfer-Encoding: chunked` and no `Content-Length`. uvicorn reads chunked bodies; `http.server` reads no body at all, and has no chunked decoding.
  - asyncio sets `TCP_NODELAY` on its connections. `http.server` doesn't, and its answers waited about 40 ms each for the client's delayed ACK.
  - Both faults were fixed in `http.server` only by code of the spike's own, and the conformance suite saw neither. Python's documentation says "`http.server` is not recommended for production".
  - *Considered:* `http.server` with that code, which leads on most of the spike's numbers by margins the lottery won't feel: 8 packages, not 14; 27.8 MiB idle, not 32.8; 811–816 requests a second at the cap of 3, not 657–679. It stays the fallback. *Not measured:* uvicorn with a bare ASGI app and routes by hand (3 packages not 6), and Starlette with plain `def` handlers on its thread pool.
- **Nothing blocking on the event loop:**
  - Every database call goes through the asyncio pool (`create_pool_async`), awaited.
  - A library call that waits on the network or a disk runs on a thread (`asyncio.to_thread`), with a timeout of its own: the token keys' refresh for an unknown key ID, an outside fetch (ADR 0021), a file read after start.
  - Computation stays on the loop when the contract's limits bound it, as the lottery's math is bounded; anything longer goes to a thread.
  - The helper package's loop watch logs a warning when the loop wakes more than 0.5 s late, so a blocked loop shows in the log as itself, not as a slow database. It's the spike's instrument (`watch_loop`), kept as it is.
- **Starlette's `request.url` is never read.** Starlette's two advisories of the past year that poison it (CVE-2026-48710, CVE-2026-54282) don't reach a service that takes the query from `scope["query_string"]` and its path parameters from the router. The test stage fails on `request.url` anywhere in the service or the helper package.
- **Unknown paths and methods answer 401** with `WWW-Authenticate: Bearer`, through Starlette's 404 and 405 handlers, as quake watch's do. A signed-in route takes the user from a `@signed_in` decorator, which runs ADR 0007's check and passes the handler the token's `namuroh_uid`. Starlette's `AuthenticationMiddleware` isn't used: its refusals are plain text, without `WWW-Authenticate` or the contract's error shape.
- **The body cap is the service's own:** read from the request's stream, chunk by chunk, so a chunked body is cut off as it arrives (uvicorn sets none). uvicorn's other limits stay at their defaults. Behind the gateway they matter less, and they weren't tested.
- **The image:**
  - `python:3.15-slim-trixie`, pinned by digest: the migration runner's. Stages for the types (`gen`, `gen-out`), the packages, the code, the tests (`test`) and the runtime, which is the last, default stage.
  - Packages installed with `--require-hashes` from a pip-compile lock (`requirements.txt`, compiled from `requirements.in` in that image), into their own folder (`pip install --target /app/deps`) on `PYTHONPATH`, never into the base image's `site-packages`.
  - **The standard library compiled in the build** (`python -m compileall -j 0 /usr/local/lib/python3.15`, 20.7 MB of bytecode, 7.8 MB gzipped). The base image ships it without bytecode, and a read-only image run with `PYTHONDONTWRITEBYTECODE=1` can't cache any, so every start, and every health check, compiled each module it imported. Compiled:
    - the imports took 0.31 s, against 0.92 s as shipped;
    - the first answer came 618 ms after the start, against 1,230 ms;
    - a health check took 33 ms, against 115 ms.
  - The service's code compiled too, with freshly generated types and the contract it checks, never the committed copy.
  - **pip removed from the runtime stage** (`python -m pip uninstall -y pip`). Nothing in a running service installs anything, its root is read-only, and pip is 12.6 MB that nothing uses. *Not tried in the spike:* the lottery's first image is the first without it. The migration runner keeps its pip. Its image isn't run read-only, and changing it is outside this revision.
  - A system user, 10001, with no home and no shell; `python -P`, so the working folder isn't on `sys.path`. Not `-I`, which would ignore `PYTHONPATH`.
  - **Run read-only from its first release** (`read_only: true`, no tmpfs) and with `cap_drop: [ALL]`, in both compose files. Neither Python, python-oracledb's thin mode nor uvicorn writes a file. The deployer's allowlist (`deploy/deployer/plan.py`) accepts both settings today. *Done (revision 2026-12-28):* `no-new-privileges:true`, which the spike also set, waited for #251. The allowlist now accepts it as its one security option, and each compose file's `x-locked` gives every service all three settings (ADR 0011, revision 2026-12-23).
- **The health check:**
  - **The check itself:** the helper's bare-socket probe (`python -P -m <helper>.healthcheck`) against the loopback liveness listener (ADR 0019's revision of 2026-12-18). It reads the answer to its end.
  - **The interval:** every 30 s, after a start checked every second (`interval: 30s`, `start_period: 30s`, `start_interval: 1s`, `timeout: 5s`, `retries: 3`).
  - **Why not every 2 s, as the other services:** each check starts an interpreter, 33 ms and a brief 20 MB in the container. Every 2 s, that's under 2% of one CPU for as long as the service runs. Nothing reads a service's health once it is up: the deployer's `compose up --wait` and `depends_on` read it at start, and `start_interval` keeps that fast. The deployer reads Keycloak's health later, and no other.
  - *Not tried:* `start_interval` (Docker Engine 25 and later; production installs 29, `infra/host/docker.sh`) under the deployer's `--wait`. If it doesn't hold, the interval is 2 s, as the others'.
- **One log format.** The helper writes JSON lines on stdout, `{"time","level","msg",…}`, as the other services do, and nothing else is written:
  - uvicorn's own loggers (`uvicorn`, `uvicorn.error`) go through a handler of the helper's, at INFO;
  - so does the asyncio loop's exception handler, for a task that failed with no one awaiting it;
  - uvicorn's access log stays off. The service logs its refusals itself (ADR 0007, item 12), and an access line would put every query string in the log.

  Without this, uvicorn's lines reach Python's last-resort handler: plain text on stderr, warnings and errors only (the spike's `log_config=None`).

**Committed copies.** The generated code is committed, for editors and review. Builds never use it. CI runs `tools/contracts/check.sh`, which validates every contract, regenerates each service's types and fails on any difference. A service generates types when its Dockerfile has a `gen-out` stage, from `contracts/<service>`.

**Compatibility.**
- Schemas stay open: no `additionalProperties: false`. Readers ignore fields they don't know.
- Adding an optional field is the one compatible change. Every other change is breaking, and is meant to fail a build. S4 tried four kinds (below); others, such as a new enum value, were not tried.

**Rules per language,** for the per-service checklist beside ADR 0007's auth items:
1. **Go services that produce contract types run exhaustruct on them,** so a new required field fails the lint instead of going out as a zero value. exhaustruct 4.0.0 is rebuilt with `golang.org/x/tools` 0.54.0, since the 0.35.0 it pins can't read Go 1.27's package data. Its command also ignores `-i` and `-e`: it compiles the patterns before parsing the flags, so it checks every struct literal, not only the contract's. A service's lint stage builds a small `main` that passes the pattern through the analyzer's `Config` instead (`services/whoami/Dockerfile`).
2. **Go handlers refuse a body of `null` themselves.** Not built in S4; built in Go's helper package as `DecodeJSON` (#38).
3. **TypeScript services check everything they take in at a trust boundary** against JSON Schema at runtime, with Ajv (`Ajv2020`, strict, with ajv-formats; no coercion, no defaults, no removing fields), before giving it a generated type (revision 2026-12-19, #48):
   - **request bodies**, after a size cap, since a long string's check takes time (a 10 MiB string took 160 ms to refuse). `null`, an empty body, two values and text that isn't JSON are refused before Ajv, as Go's `DecodeJSON` does. So is text with a **lone surrogate** (an unpaired `\ud800` escape, in a value or a key): JSON allows it and `JSON.parse` keeps it, but node-oracledb stores U+FFFD in its place, so the value saved wouldn't be the value checked. serde_json refuses it while parsing;
   - **path parameters**, against their schema in the contract;
   - **queries:** each declared parameter read as the type its schema gives, by the JSON grammar for `number` and `integer`, never `Number()` or Ajv's `coerceTypes`, which accept `0x10`, `+5` and, coerced to `null`, `Infinity`; `true` or `false` for `boolean`. A parameter given twice is refused, and undeclared ones are ignored. The object is then checked like a body. This is rule 4 in TypeScript; the reader joins the helper package when a TypeScript service first takes a number in a query;
   - **outside data** (ADR 0021): the source's body against its feed schema, before anything is written.

   The schema is the contract itself (or the feed's), loaded at start, so the check and the types can't drift. **Answers from the platform's own services are cast, not checked** (`await response.json() as Manifest`): the service that sends them checks what it stores, and the conformance suite checks its answers. One exception: **the renderer checks each page against the contract's `Page` before writing its public file** (`services/app/render/check.ts`, compiled at start), since that file is what everyone reads. **The browser app casts** what it receives (`services/app/src/api.ts`): it comes from the gateway on the app's own origin, any check made in the browser a visitor could skip, and Ajv compiling there is refused by the app's CSP (evidence).
4. **Rust services check every request body and query against the contract's JSON Schema at runtime,** with `jsonschema` (draft 2020-12), before serde types it. An empty body, `null`, two values and text that isn't JSON are refused before it. A query is read parameter by parameter as the type its schema gives (`number`, `integer`, `boolean`, `string`), a parameter given twice is refused, and parameters the schema doesn't declare are ignored, as unknown fields are.
   - **`number` and `integer` by the JSON grammar,** as TypeScript (rule 3) and Python (rule 7) read them (revision 2026-12-23, #201; decided 2026-12-23): serde_json's parser, with no whitespace around the value. So `2.5`, `-122.3`, `5` and `5e0` are numbers, and `+5`, `.5`, `5.` and `05` are refused. An `integer` is such a number whose fraction is zero, so `5.0` is 5 (decided 2026-12-22). Never `parse::<f64>()` or `parse::<i64>()` alone: both take `+5` and `05`, and `parse::<f64>()` takes `.5`, `5.`, `NaN` and `inf` too.
5. **Rust services enable serde_json's `float_roundtrip`.** Without it serde_json reads some decimals to a neighboring double: `0.9999999999999999` became `1.0`, so a body just under `minimum: 1` passed the check and was saved. The conformance suite caught it. TypeScript needs nothing like it: `JSON.parse` reads decimals exactly (#48).
6. **Every integer in a contract has a `maximum` of 9007199254740991 (2^53 − 1) or less,** or is sent as a string (revision 2026-12-19, #48). `JSON.parse` rounds a larger one to a neighboring double, and no validator in JavaScript can see it: `9007199254740993` reads as `9007199254740992`, which Ajv accepts as a valid `integer`. Go and Rust read it exactly, so without the limit a TypeScript reader and the others would disagree on the value.
7. **Python services check every request body, query and path parameter against the contract's JSON Schema at runtime,** with jsonschema-rs (`Draft202012Validator`, formats checked, compiled once at start from `contract.json`). Only then does `msgspec.convert(…, strict=False)` give the value a generated type (revision 2026-12-22, #201).
   - **Bodies:** a size cap first, on the request's stream. Then msgspec's JSON parser (`msgspec.json.decode`, with no type). It refuses text that isn't JSON, two values, `NaN`, `Infinity`, a number past a double (`1e400`) and a lone surrogate. An empty body and `null` are refused by name, as Go's `DecodeJSON` does. Then the schema.
   - **Queries:** read from the raw query string (`scope["query_string"]`), percent-decoded as UTF-8, or refused. Each declared parameter is read as the type its schema gives:
     - `number` and `integer` by the JSON grammar, then msgspec's parser;
     - `true` or `false` for `boolean`.

     A parameter given twice is refused, and undeclared ones are ignored, as unknown fields are. The object is then checked like a body.
   - **Path parameters:** against their schema.
   - **`strict=False` only after the schema has passed the value,** so that a JSON Schema integer written `5.0` becomes `5`. Every other mismatch has already been refused.
   - **Never** any of these, in a service or its helper package:
     - `json.loads` on a request: it takes `NaN` and lone surrogates;
     - `int()` or `float()` on a query value: they take `+5`, ` 5`, `5_0`, `NaN` and Arabic-Indic digits;
     - for a contract's `pattern`, Python's `re`, its `jsonschema` package, or msgspec's `Meta(pattern=…)` alone. All three let `$` match before a final newline, which ECMA-262 doesn't, and the contract means ECMA-262. jsonschema-rs reads patterns as ECMA-262 does. Oracle's `regexp_like` matches before a final newline too, so a database check on a pattern adds `instr(x, chr(10)) = 0`, or a fixed length.
8. **Python services type-check with `mypy --strict`** in their test stage, over the service, its generated types and the helper package (revision 2026-12-22, #201). The breaking-change table below holds for Python only through a type check, as S4's Python caller ran it: without one, a renamed field fails at run time, not in the build. *Run* on the spike's code (2026-12-29, mypy 2.5.0, Python 3.15.3; revision 2026-12-29, #201): 52 errors, every one the spike's own missing annotations, none from a library or the generated Structs, and no stubs needed; a typed copy passes. python-oracledb 26.2.0 leaves its connections' `__enter__`, `__aenter__` and `__await__` unannotated, so a connection used straight from `acquire()` is `Any`, and a misspelled method passes the check. The service binds the connection with its type before entering it.

**Where the rules live** (proposed after S4; the first two built in Phase 1):
- **One conformance suite for every service,** whatever its language. It's a black-box HTTP test run in CI, and covers S4's body checks (`null`, missing fields, out-of-range values) and ADR 0007's token checks. It is the one place the rules are checked across languages, and it sits outside the request path. *Built* (`tools/conformance/`, #37): it reads each service's contract and, for every operation that takes a body, sends `null`, an array, each required field missing or `null`, each field of the wrong type, each length or range limit broken by one, a body that isn't JSON, two JSON values and an empty body, each expecting 400 with the error shape; and a valid body with an unknown field, which must be accepted. Every success, for a new user with no data, must match the contract, which catches an empty list sent as `null` instead of `[]`.

  *Widened (revision 2026-12-22, #201):* four checks, each of which one of the spike's Python readers got wrong while the suite passed it:
  - **A write sent chunked.** Every operation that takes a body is also sent a valid body with `Transfer-Encoding: chunked` and no `Content-Length`, in two chunks, as the gateway sends every write. It must be answered as the same body sent whole is. Both are sent after a first whole write, so a conditional create compares two replacements (revision 2026-12-23, #201).
  - **A final newline.** A string with a `pattern`, in a body, a query or a path, is sent a valid value with a final `\n`. It must be refused with 400. The suite's own validator, Python's `jsonschema`, lets `$` match before a final newline too, so the suite reads the pattern as ECMA-262 to build the case (`ecma_search`, each `$` outside a character class read as `\Z`), and sends it only where the pattern refuses it there. A body's string with a pattern needs an example, as a parameter does: the suite sends it as the valid value (revision 2026-12-23, #201).
  - **`5.0` for an integer.** An integer, in a body or a query, is sent its valid example with a zero fraction. JSON Schema counts that an integer, so it must be accepted, in every language (decided 2026-12-22; see "Consequences"). *Done (revision 2026-12-23, #201):* quake watch's query reader refused it, and the check landed with its fix (#279).
  - **`NaN`.** A body with `NaN` where a number goes, and a query number written `NaN`, must be refused with 400. It is sent for an integer too, an integer being a number in JSON Schema (revision 2026-12-23, #201).

  *Widened again (revision 2026-12-23, #201):* **a query number spelled as JSON doesn't write one.** A number or integer query parameter is sent with a plus sign, a leading zero, no digit after the point and none before it (`+4.5`, `04.5`, `4.`, `.5`), each only where its lenient reading (Python's `float()`) is a valid value. Each must be refused with 400, in every language (rule 4).

  *Widened once more (revision 2026-12-28, #201):* **required and paired query parameters,** which the lottery's contract is the first to have. A required query parameter is sent, with its example, on every call to its operation, the public read with no token included, so each check still breaks one rule alone. For each pair an operation declares with `x-namuroh-at-most`, each bound of either parameter is sent with a value of the other that keeps the order, and the two in the wrong order must be refused with 400 and the error shape.
- **A small helper package per language,** shared by that language's services. Each holds decoding that refuses `null`, ADR 0007's token check and the error shape, so each rule is written once per language, not once per service. *Built for Go* (#38). *Built for Python* (revision 2026-12-22, #201): `namuroh`, a package that holds:
  - the request checks (rule 7) and the error shape;
  - ADR 0007's token check, with its key cache and the `@signed_in` decorator, from the lottery's slice 4, the first slice that checks a token (revision 2026-12-28, #201). Until then, the tag `archive/spike-py-service` holds its code (`pyspike/token.py`);
  - the configuration reader, with `<NAME>_FILE` for each secret (ADR 0013);
  - the JSON log lines and uvicorn's handler;
  - the liveness listener and the health check;
  - the loop watch;
  - the pools' settings and their retry (ADR 0010).

  It is shared by the lottery calculator and Stage 5's accounts. Its name doesn't shadow the standard library, as `platform` would.
  - **Where it lives:** in the lottery's folder (`services/lottery/namuroh/`) until accounts needs it, then in `libs/python/` (ADR 0012), as Go's lives in whoami.
  - **Its tests** run in the lottery's test stage. The spike's offline checks, under the tag `archive/spike-py-service`, become pytest cases there: `check/hostile.py`, 36 bodies and 19 queries checked against what the contract means, and, with the token check in slice 4, `check/keys.py`, the key cache against a key server that counts fetches.
- **Optionally, a generic guard at the gateway:** refuse bodies that aren't JSON objects, and bodies over a size limit. It knows no contract, so contract changes never touch the gateway. It's a second line only; services keep their own checks.
- **Not a single runtime handler for all languages.** Three were considered:
  - **The gateway validating every body against the contracts** would tie every service's releases to the gateway's, and miss calls between services.
  - **A sidecar proxy per service** adds a process to each service on a small VM.
  - **One core library behind FFI or WebAssembly** would need cgo for Go, which breaks its static builds, plus a compiled extension for Python.

  Most rules also come from a language's own type system (Go's zero values, TypeScript's erased types), which nothing outside the code can check.

## Evidence

S4, locally (Mac arm64, Docker), 2026-12-10:

| Pass item | Result |
|---|---|
| Exchange (step 3) | Each caller decoded `GET /manifest` and sent a `POST /heartbeat`, all through the generated types |
| Breaking changes (step 4) | Every change that can break a language fails its build. The one gap, a new required field in a response, fails only the Go lint (below) |
| Stale-code check (step 5) | Passes as committed. With an optional field added and nothing regenerated, it reported all four languages stale and exited 1 |
| Runtime dependencies | Go: standard library only. Rust: `serde`, `serde_json`. TypeScript: none, the types are erased. Python: `msgspec` (a JSON library), `enum`, `typing` |

Breaking changes, with each language's unchanged code built against regenerated types:

| Change | Go (service) | Rust | TypeScript | Python |
|---|---|---|---|---|
| A field renamed | fails | fails | fails | fails |
| A new required field in a request | builds; its decoder refuses heartbeats without it | fails | fails | fails |
| A new required field in a response | **builds**, sends `"owner": ""`; **the lint fails** | builds | builds | builds |
| A field's type changed (integer → string) | fails | fails | fails | fails |

Also checked:
- openapi-spec-validator 0.9.0 accepts `openapi.yaml` and fails a misspelled `$ref` target ("'/$defs/Manifst' does not exist"). `contract.json` passes the 2020-12 meta-schema.
- Two fresh runs generated byte-identical code in all four languages.
- Go's generated decoder refused heartbeats with a required field missing (400), a status outside the enum, `load` above its maximum, or a `sent_at` that isn't a date-time. It accepted a body of `null`: its required-field checks skip a null body, so `null` became a heartbeat with every field empty, and the service answered 200.
- `--capitalization`, tried on whoami's contract 2026-12-12: `namuroh_uid` became `NamurohUID` and `id` became `ID`, and nothing else changed. In a test schema, `service_id`, `build_url` and `uid_list` became `ServiceID`, `BuildURL` and `UIDList`, while `identity`, `valid`, `fluid`, `ids` and `urls` kept their default names.
- With open schemas, every reader ignored a field it didn't know (a newer service's `owner_team`). With `additionalProperties: false`, only Rust refused the newer manifest: typify added `deny_unknown_fields`, go-jsonschema generated identical code for open and closed schemas, datamodel-code-generator didn't make msgspec forbid unknown fields, and TypeScript can't check. Closed schemas would make every new field a breaking change for Rust readers only.

**TypeScript as a server** (spike `spikes/ts-service`, 2026-12-17): whoami's contract served by Node 26 passed the conformance suite, 85 of 85, the 12 body checks included. With the validator removed, 7 failed: `{"text": 5}` was saved and answered 201 with `"text": 5`, breaking the contract; the others reached the database and got 500s (`ORA-01400`, `ORA-12899`).

**TypeScript at a trust boundary** (spike `spikes/ts-validator`, 2026-12-19, Linux arm64, Docker; Node 26.15, Ajv 8.20.0, ajv-formats 3.0.1; #48):
- **The pages service under the conformance suite:** 221 of 221 as it is. With every Ajv check turned off (a mutation), 6 of its 35 unit tests failed, so the image wouldn't build; with those skipped, **85 of 221 conformance checks failed**: 20 of the 25 body checks and 65 path checks. All 11 reserved slugs (`admin`, `api`, `login` and the rest) were saved and published as pages (201); only the renderer's own slug check kept their files from being written. With the body check alone off, 20 failed: 3 broken pages were saved (a `title` of `5`, answered as `"title": 5`; a `description` of `5`; 200,001 characters of Markdown), and 17 reached the database and got 500.
- **55 hostile inputs** (a body with numbers, pages' shapes, an integer ID, USGS's feed): the generated types alone got 44 wrong, Ajv none. Among them: every range (`0.9999999999999999` under a minimum of 1 included), every wrong type, every length, a `url` of `javascript:alert(1)` in the feed, and a maintenance page's JSON. The renderer's hand-written check then in place let 5 of 7 broken pages through.
- **Numbers:** `JSON.parse` keeps `0.9999999999999999 < 1` and `2000.0000000000002 > 2000`, and Ajv refused both. `1e400` parses to `Infinity`, which `JSON.stringify` writes as `null`; Ajv refuses it. `9007199254740993` reads as `...992`, and Ajv accepts it (rule 6).
- **18 queries:** strings into Ajv as they come, 4 wrong (every valid number refused); Ajv's `coerceTypes`, 4 wrong; `Number()`, 3 wrong; the JSON grammar per declared parameter, none.
- **A lone surrogate:** `"a\ud800b"`, written through the pages service's store, was stored as `61 ef bf bd 62` (U+FFFD) in Oracle Free's AL32UTF8, and read back as `"a\ufffdb"`. A Rust reader gets valid UTF-8, `"a\u{fffd}b"`; serde_json itself refuses the escape ("unexpected end of hex escape"). Go's `encoding/json` replaces it with U+FFFD, with no error.
- **Ajv's cost on a server:** 1.37 MB of packages; 59–91 ms to import and 121–206 ms to compile the pages contract (5 cold starts); 0.43 µs for a small body, 3.3 ms for the largest page.
- **Ajv's cost in the browser,** against the app's bundle then (31,087 bytes gzipped): compiling at runtime, +45,474 bytes gzipped (+146%), and under Node's `--disallow-code-generation-from-strings`, the restriction a CSP without `'unsafe-eval'` applies, `ajv.compile` failed; Ajv's standalone code, +3,834 bytes (+12%).
- **USGS's feed schema** (the quakes spike's `feed.schema.json`, under the tag `archive/spike-quakes`) failed Ajv's strict mode at start: its `coordinates` tuple has no `maxItems`.

**Rust as a server** (spike `spikes/quakes`, 2026-12-18, Oracle Free): a quakes-like contract (public `GET /quakes` with six query filters, optional fields, coordinates as numbers; signed-in `GET` and `POST /places`) served by axum passed the conformance suite with two additions in the spike, `type: number` in bodies and query parameters: 109 of 109 checks (47 token checks, 27 bodies, 32 queries, 2 answers for a new user, 1 public read; 5 skipped, as the contract has no path parameters or conditional writes). With the runtime check off (`SKIP_SCHEMA_CHECK=1`, a mutation), 17 checks failed, every number range in a body or a query: `latitude` just past 90 was saved and answered 201, and `limit=501` answered 200.

**Python as a server** (spike `spikes/py-service`, 2026-12-20, namurim: Linux arm64, 4 CPUs, rootless Docker 29.10.1; Oracle Free 23.26.4). The spike served a placeholder contract (two public reads with an integer, a number and a pattern in the query and the path; a signed-in list and a write) two ways: Python's `http.server` (A) and Starlette on uvicorn (B).
- **The conformance suite: 97 passed and 4 skipped, in each candidate,** run as a non-root user with a read-only root and every capability dropped. None of the 68 tokens it sent was in either log.
  - The 97: 47 token checks, 27 bodies, 16 queries, 5 public reads and 2 answers.
  - The 4 skips: 3 conditional writes (none in the contract) and 1 query parameter with no example.
  - With the schema check off, the Structs alone (a mutation), it still passed 97. The suite sent nothing they got wrong, hence the checks added above.
- **36 hostile bodies and 19 queries,** each read four ways against what the contract means:

  | Way | Bodies wrong | Queries wrong |
  |---|---|---|
  | msgspec's parser, then jsonschema-rs, then `msgspec.convert` | 0 | 0 |
  | the Structs alone (`msgspec.json.decode(raw, type=…)`) | 3 | 2 |
  | msgspec's parser, then Python's `jsonschema` 4.26.0 | 1 | 0 |
  | `json.loads`, then `jsonschema`; queries by `parse_qs` and `int()` or `float()` | 4 | 8 |

  Oracle's `regexp_like` matched `'game-a' || chr(10)` against `^[a-z0-9-]{1,32}$` too (the spike's `measure/regexp.py`, under the tag `archive/spike-py-service`), though not `chr(13) || chr(10)`.
- **Writes sent chunked,** as the gateway's code sends them (`measure/chunked.py`, under the same tag), in each candidate: one chunk, 201; two chunks, 201; over the cap, 400. Through the gateway itself: not run.
- **Startup and memory,** with the standard library compiled, median of 3:

  | | A | B |
  |---|---|---|
  | From the start to the first answer | 550 ms | 618 ms |
  | Private memory (RssAnon), idle | 27.8 MiB | 32.8 MiB |
  | Private memory, peak under 8 workers at the cap of 3 | 29.9 MiB | 39.3 MiB |

  B served 657–679 requests a second at p50 11.0–11.4 ms, against A's 811–816 at p50 9.1 ms. A reached those numbers only after it buffered each answer into one send and turned off Nagle's algorithm; before, it served 204–240 a second.
- **The health check, median of 10:**

  | Check | Standard library as shipped | Compiled |
  |---|---|---|
  | `urllib.request` | 302 ms | 85 ms |
  | A bare socket | 115 ms, 24.7 MB peak | 33 ms, 20.4 MB peak |
  | `python -c pass` | 21 ms | 16 ms |
- **On a busy machine,** while other stacks' databases started (load average 4–8), Oracle Free's commits stalled for seconds (`log file sync`). Each candidate then answered a few requests 503 after their 5 s wait for a session, as the pool's wait is meant to: 3–9 of 3,700–7,400 in B's three runs. On a quieter machine, none, and B's loop watch logged nothing.
- **The packages, against PyPI and GitHub's advisory database** (both read 2026-12-20): each was pinned at its latest release, and no pinned version has an open advisory.

**The conformance suite against whoami** (#37, 2026-12-13): every check passed. Broken on purpose, whoami failed it when it sent an empty list as `null` (5 failures). It still passed when it let a `null` body through: whoami's `NewNote` refuses `null` anyway, because the generated decoder turns it into an empty `text`, which `minLength` refuses. A contract like that can't show whether the service refuses `null` on purpose; the service's own unit tests have to.

## Consequences

- **Go** checks what it decodes, but its generated decoder parses each message twice: into a map for the required-field checks, then into the struct. exhaustruct requires every field in each contract struct literal, optional ones too.
- **Rust** checks what it receives with `jsonschema` against the contract (rule 4), then decodes it with serde. Runtime dependencies beyond `serde` and `serde_json`: `jsonschema` (103 of the build's 300 crates are under it, many shared), and `regress`, which typify's generated code uses to check `pattern`s. Since typify 0.11.0 (revision 2026-12-22), also `json-serde`, "runtime serde helpers for esoteric JSON semantics", published by typify's authors: the generated types now refuse `null` for an optional property, as the contract's schema already did. It adds one crate to the build, and needs only `serde_core`. With `regress`, it is the second exception to S4's criterion that no generator adds a runtime dependency beyond a JSON library. The other choice was holding typify at 0.10.2 behind a Dependabot ignore, like schemars, which stays at 0.8 until typify supports 1.x. The image is 69.8 MB uncompressed, 15.9 MB compressed, the binary 10.7 MB.
- typify makes one newtype per constrained string, even when two shapes' constraints are equal (`NewPlaceName`, `PlaceName`): moving a value between shapes needs a `try_from`.
- **TypeScript** checks what it receives with Ajv against the contract (rule 3). That is a runtime dependency, 1.37 MB with its four dependencies and ajv-formats, and 60–90 ms to import and 120–210 ms to compile a contract at start. The renderer's image carries it too, in 6.2 MB of `node_modules`. The browser bundle carries none.
- **Text with a lone surrogate** is refused by TypeScript and Rust, but Go stores U+FFFD in its place. whoami's notes are read only by their writer; a Go service storing text that others read would want rule 3's refusal too.
- **Python** checks what it receives with jsonschema-rs against the contract (rule 7), after msgspec's parser, and then converts it with msgspec. It type-checks with mypy (rule 8; revision 2026-12-22, #201).
  - **The runtime dependencies beyond msgspec:** jsonschema-rs, 14.6 MB, a compiled extension from the project behind Rust's `jsonschema` crate; and the HTTP layer, Starlette and uvicorn with their four.
  - **jsonschema-rs is 0.x,** where a minor release may break, and it released 78 times in the past year. A break reverts the whole monthly pip group (ADR 0016).
  - **h11,** uvicorn's parser, has had no release in 20 months. Its last fixed a flaw that accepted malformed chunked bodies (CVE-2025-43859).
- **The image** (Starlette on uvicorn): 214.8 MB of files, of which 144.9 MB is the base image and 20.7 MB the compiled standard library; 79.2 MB gzipped. It runs read-only.
- **An integer written `5.0` is accepted in every language,** as the contract's JSON Schema means (decided 2026-12-22, #201). Python and TypeScript accept it already: jsonschema-rs and Ajv count it an integer, as JSON Schema does. Rust refused it:
  - quake watch's query reader answered `limit=100.0` with 400 (`limit must be an integer`), since `services/quakes/src/check.rs` read an integer with `parse::<i64>()`. Run with the suite's `5.0` check before the fix, quake watch failed that check alone: 1 failed, 65 passed, 38 skipped. With the fix, 66 passed (revision 2026-12-23, #201);
  - serde_json, like Go's `encoding/json`, won't decode it into an integer field. No Go or Rust contract has an integer in a body today.

  So quake watch's query reader takes an integral number by the JSON grammar, and a future Go or Rust body integer is read the same way: `5.0` and `5e0` are 5, and `+5` and `05`, which `parse::<i64>()` accepted, are refused. The fix landed in #279, with the suite's `5.0` check (revision 2026-12-23, #201). *Considered:* refusing it everywhere, a rule that integers are written without a fraction or an exponent. The schema can't say that, so Python and TypeScript would have to refuse it themselves.
- **A query number is read by the JSON grammar in every language** (decided 2026-12-23; rule 4, revision 2026-12-23, #201). Quake watch read one with `parse::<f64>()`, which takes `+5`, `.5`, `5.` and `05`, where TypeScript and Python refuse them. Run with the suite's spelling check before the fix, quake watch failed 20 checks, 4 for each of its 5 query numbers, and passed 69, `limit`'s three spellings among them, refused since #279; with the fix, 89 passed (38 skipped in each run). Every value it accepted before keeps its double, and every refusal its answer; its unit tests pin both (`services/quakes/src/check.rs`).
- **Upgrading a generator or formatter** changes the generated code, so the committed copies are regenerated with it (`tools/contracts/check.sh --write`).
- **Sizes.** Tool images are for builds only. Their times are from scratch with download caches warm, so mostly compile time:

| | Runtime image | Tool image, build time |
|---|---|---|
| Go service (distroless static) | 12.1 MB | 1.13 GB, 19 s |
| Rust caller (distroless cc) | 39.8 MB | 865 MB, 42 s |
| TypeScript caller (Node 24 slim) | 261 MB | 323 MB, 4 s |
| Python caller (Python 3.14 slim) | 191 MB | 326 MB, 15 s |
| Python service (Python 3.15 slim, Starlette on uvicorn; revision 2026-12-22) | 214.8 MB of files, 79.2 MB gzipped (355.2 MB by `docker image inspect` with the containerd image store) | not measured |

## Open for Phase 1

- **Several schema files,** such as one per service, with `$ref` between them. Not tried.
- **Unions (`oneOf`), nullable fields, maps and recursive types.** Not tried.
- **Rust or TypeScript as a server.** In S4 both ran only as callers. *TypeScript's is done (revision 2026-12-17, #44).* *Rust's is done (revision 2026-12-19, #44).* *Python's is done (revision 2026-12-22, #201):* it ran as a caller in S4, and as a server in the Python service spike. *Done (revision 2026-12-23, #201):* **the conformance suite's number and query checks** (the quakes spike's `conformance/quakes_numbers.py` and `conformance/test_query.py`, under the tag `archive/spike-quakes`) moved into `tools/conformance/` with Stage 3's first slice.
- **Rolling out a breaking change across services that deploy separately:** versioning (`Manifest.version`), and running old and new side by side.
- **Reporting the null-body behavior** to go-jsonschema.
- **Whether a TypeScript service at a trust boundary needs a runtime validator.** *Decided (revision 2026-12-17, #48):* yes, rule 3. *Widened (revision 2026-12-19, #48):* paths, queries and outside data too, the renderer's check, rule 6, and the Ajv strict compile.
- **Quake watch's integer IDs** (`Place.id`): rule 6's `maximum` once Stage 3's first slice is merged.
