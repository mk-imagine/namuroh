# ADR 0008: Contract format and generated types

**Status:** Accepted (2026-12-11). Proposed 2026-12-10. **Revised 2026-12-12:** Go's settings add `--capitalization` (#46), and every image a generator runs in is pinned by digest, which the contracts check enforces (#41). **Revised 2026-12-13** (proposed and accepted the same day): the conformance suite and Go's helper package are built (#37, #38), and exhaustruct's command needs a workaround (#88). **Revised 2026-12-17** (proposed and accepted the same day): TypeScript as a server, and its runtime validator (#44, #48). **Revised 2026-12-19** (proposed 2026-12-18, accepted 2026-12-19): Rust as a server, and its request checks (#44). **Revised again 2026-12-19** (proposed and accepted the same day): TypeScript's checks at a trust boundary, rule 3 widened to paths, queries and outside data, the renderer's check, lone surrogates refused, integers within 2^53 − 1 (rule 6), and every contract compiled by Ajv in the contracts check (#48). **Revised 2026-12-22** (proposed 2026-12-20, accepted 2026-12-22): typify 0.11.0, whose generated code adds a second runtime crate, `json-serde`, from typify's own authors; and Rust's request check on `jsonschema` 0.66 (#248, #246).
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

**One generator per language:**

| Language | Generator | Settings |
|---|---|---|
| Go | go-jsonschema 0.24.1 | `--package contract --tags json`, and `--capitalization` for `API`, `ID`, `UID` and `URL` |
| Rust | typify 0.11.0 (revision 2026-12-22; 0.10.2 before), through the program in `rust/gen/` | `uuid`, `date-time`, `date` and `uri` strings become `String` |
| TypeScript | json-schema-to-typescript 16.0.0 | `--additionalProperties false`, `--unreachableDefinitions` |
| Python | datamodel-code-generator 0.111.0 | Emits `msgspec.Struct` |

- `rust/gen/` is `cargo typify`'s own code, about 40 lines, with that mapping added. `cargo typify` would add `uuid` and `chrono` at runtime, and its command line can't change that.
- Go's `--capitalization` makes fields read `ID` and `NamurohUID`, not `Id` and `NamurohUid`. It matches whole words only, and not plurals: `ids` stays `Ids`.
- TypeScript's `--additionalProperties false` closes the shapes' generated interfaces, so a typo in an object literal fails the type check. It changes the TypeScript types, not the schemas. `--unreachableDefinitions` generates the `$defs`, which the root schema doesn't refer to.
- **Generation runs at build time, in Docker.** Each Dockerfile's `gen` stage generates the types, and its `build` stage compiles or type-checks against them.
- **Each generator's whole toolchain is locked,** because formatters shape the output: prettier, black and isort, and rustfmt. The locks are an npm lockfile, frozen pip requirements, the generator's `Cargo.lock`, rustfmt from the pinned Rust image, and `go install …@version`.
- **Every image a generator runs in is pinned by digest,** as ADR 0004 pins Keycloak, since the formatters come from them and a re-pushed tag could change the generated code. The contracts check fails on an image pinned by tag alone.

**TypeScript as a server** (revision 2026-12-17, #44): Node's own `node:http`, no framework. Node runs the `.ts` files directly; `tsc` only checks them, in the build. The runtime dependencies are the validator (Ajv and ajv-formats), the token library (ADR 0007) and the driver (ADR 0002). The validator is a deliberate exception to S4's criterion: it is the one way TypeScript checks what it receives, and it reads the contract rather than generated code. The renderer (`services/app/render/`) carries it too, for the check before a public file is written (rule 3). The browser app doesn't.

**Rust as a server** (revision 2026-12-19, #44): axum 0.8, the gateway's framework. The types come from typify, with the settings above unchanged. **Every request body and every query is checked against `contract.json` at runtime** with the `jsonschema` crate (0.66 since 2026-12-22, 0.37 before; no default features, so it fetches no remote `$ref`s), compiled once at start, before serde gives it a generated type. As in TypeScript, the schema is the check and can't drift from the contract; the generated types are the shape. typify's types alone are not enough: they check string lengths and patterns (as newtypes), but not number ranges, so `{"latitude": 1000}` decodes into a valid `NewPlace`.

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
5. **Rust services enable serde_json's `float_roundtrip`.** Without it serde_json reads some decimals to a neighboring double: `0.9999999999999999` became `1.0`, so a body just under `minimum: 1` passed the check and was saved. The conformance suite caught it. TypeScript needs nothing like it: `JSON.parse` reads decimals exactly (#48).
6. **Every integer in a contract has a `maximum` of 9007199254740991 (2^53 − 1) or less,** or is sent as a string (revision 2026-12-19, #48). `JSON.parse` rounds a larger one to a neighboring double, and no validator in JavaScript can see it: `9007199254740993` reads as `9007199254740992`, which Ajv accepts as a valid `integer`. Go and Rust read it exactly, so without the limit a TypeScript reader and the others would disagree on the value.

**Where the rules live** (proposed after S4; the first two built in Phase 1):
- **One conformance suite for every service,** whatever its language. It's a black-box HTTP test run in CI, and covers S4's body checks (`null`, missing fields, out-of-range values) and ADR 0007's token checks. It is the one place the rules are checked across languages, and it sits outside the request path. *Built* (`tools/conformance/`, #37): it reads each service's contract and, for every operation that takes a body, sends `null`, an array, each required field missing or `null`, each field of the wrong type, each length or range limit broken by one, a body that isn't JSON, two JSON values and an empty body, each expecting 400 with the error shape; and a valid body with an unknown field, which must be accepted. Every success, for a new user with no data, must match the contract, which catches an empty list sent as `null` instead of `[]`.
- **A small helper package per language,** shared by that language's services. Each holds decoding that refuses `null`, ADR 0007's token check and the error shape, so each rule is written once per language, not once per service. *Built for Go* (#38).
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

**The conformance suite against whoami** (#37, 2026-12-13): every check passed. Broken on purpose, whoami failed it when it sent an empty list as `null` (5 failures). It still passed when it let a `null` body through: whoami's `NewNote` refuses `null` anyway, because the generated decoder turns it into an empty `text`, which `minLength` refuses. A contract like that can't show whether the service refuses `null` on purpose; the service's own unit tests have to.

## Consequences

- **Go** checks what it decodes, but its generated decoder parses each message twice: into a map for the required-field checks, then into the struct. exhaustruct requires every field in each contract struct literal, optional ones too.
- **Rust** checks what it receives with `jsonschema` against the contract (rule 4), then decodes it with serde. Runtime dependencies beyond `serde` and `serde_json`: `jsonschema` (103 of the build's 300 crates are under it, many shared), and `regress`, which typify's generated code uses to check `pattern`s. Since typify 0.11.0 (revision 2026-12-22), also `json-serde`, "runtime serde helpers for esoteric JSON semantics", published by typify's authors: the generated types now refuse `null` for an optional property, as the contract's schema already did. It adds one crate to the build, and needs only `serde_core`. With `regress`, it is the second exception to S4's criterion that no generator adds a runtime dependency beyond a JSON library. The other choice was holding typify at 0.10.2 behind a Dependabot ignore, like schemars, which stays at 0.8 until typify supports 1.x. The image is 69.8 MB uncompressed, 15.9 MB compressed, the binary 10.7 MB.
- typify makes one newtype per constrained string, even when two shapes' constraints are equal (`NewPlaceName`, `PlaceName`): moving a value between shapes needs a `try_from`.
- **TypeScript** checks what it receives with Ajv against the contract (rule 3). That is a runtime dependency, 1.37 MB with its four dependencies and ajv-formats, and 60–90 ms to import and 120–210 ms to compile a contract at start. The renderer's image carries it too, in 6.2 MB of `node_modules`. The browser bundle carries none.
- **Text with a lone surrogate** is refused by TypeScript and Rust, but Go stores U+FFFD in its place. whoami's notes are read only by their writer; a Go service storing text that others read would want rule 3's refusal too.
- **Python** checks what it decodes (msgspec).
- **Upgrading a generator or formatter** changes the generated code, so the committed copies are regenerated with it (`tools/contracts/check.sh --write`).
- **Sizes.** Tool images are for builds only. Their times are from scratch with download caches warm, so mostly compile time:

| | Runtime image | Tool image, build time |
|---|---|---|
| Go service (distroless static) | 12.1 MB | 1.13 GB, 19 s |
| Rust caller (distroless cc) | 39.8 MB | 865 MB, 42 s |
| TypeScript caller (Node 24 slim) | 261 MB | 323 MB, 4 s |
| Python caller (Python 3.14 slim) | 191 MB | 326 MB, 15 s |

## Open for Phase 1

- **Several schema files,** such as one per service, with `$ref` between them. Not tried.
- **Unions (`oneOf`), nullable fields, maps and recursive types.** Not tried.
- **Rust or TypeScript as a server.** In S4 both ran only as callers. *TypeScript's is done (revision 2026-12-17, #44).* *Rust's is done (revision 2026-12-19, #44).* **The conformance suite's number and query checks** (the spike's `conformance/quakes_numbers.py` and `conformance/test_query.py`) move into `tools/conformance/` with Stage 3's first slice.
- **Rolling out a breaking change across services that deploy separately:** versioning (`Manifest.version`), and running old and new side by side.
- **Reporting the null-body behavior** to go-jsonschema.
- **Whether a TypeScript service at a trust boundary needs a runtime validator.** *Decided (revision 2026-12-17, #48):* yes, rule 3. *Widened (revision 2026-12-19, #48):* paths, queries and outside data too, the renderer's check, rule 6, and the Ajv strict compile.
- **Quake watch's integer IDs** (`Place.id`): rule 6's `maximum` once Stage 3's first slice is merged.
