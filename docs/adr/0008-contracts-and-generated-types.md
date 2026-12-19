# ADR 0008: Contract format and generated types

**Status:** Accepted (2026-12-11). Proposed 2026-12-10. **Revised 2026-12-12:** Go's settings add `--capitalization` (#46), and every image a generator runs in is pinned by digest, which the contracts check enforces (#41). **Revised 2026-12-13** (proposed and accepted the same day): the conformance suite and Go's helper package are built (#37, #38), and exhaustruct's command needs a workaround (#88). **Revised 2026-12-17** (proposed and accepted the same day): TypeScript as a server, and its runtime validator (#44, #48). **Revised 2026-12-19** (proposed 2026-12-18, accepted 2026-12-19): Rust as a server, and its request checks (#44).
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

**One generator per language:**

| Language | Generator | Settings |
|---|---|---|
| Go | go-jsonschema 0.24.1 | `--package contract --tags json`, and `--capitalization` for `API`, `ID`, `UID` and `URL` |
| Rust | typify 0.10.2, through the program in `rust/gen/` | `uuid`, `date-time`, `date` and `uri` strings become `String` |
| TypeScript | json-schema-to-typescript 16.0.0 | `--additionalProperties false`, `--unreachableDefinitions` |
| Python | datamodel-code-generator 0.111.0 | Emits `msgspec.Struct` |

- `rust/gen/` is `cargo typify`'s own code, about 40 lines, with that mapping added. `cargo typify` would add `uuid` and `chrono` at runtime, and its command line can't change that.
- Go's `--capitalization` makes fields read `ID` and `NamurohUID`, not `Id` and `NamurohUid`. It matches whole words only, and not plurals: `ids` stays `Ids`.
- TypeScript's `--additionalProperties false` closes the shapes' generated interfaces, so a typo in an object literal fails the type check. It changes the TypeScript types, not the schemas. `--unreachableDefinitions` generates the `$defs`, which the root schema doesn't refer to.
- **Generation runs at build time, in Docker.** Each Dockerfile's `gen` stage generates the types, and its `build` stage compiles or type-checks against them.
- **Each generator's whole toolchain is locked,** because formatters shape the output: prettier, black and isort, and rustfmt. The locks are an npm lockfile, frozen pip requirements, the generator's `Cargo.lock`, rustfmt from the pinned Rust image, and `go install …@version`.
- **Every image a generator runs in is pinned by digest,** as ADR 0004 pins Keycloak, since the formatters come from them and a re-pushed tag could change the generated code. The contracts check fails on an image pinned by tag alone.

**TypeScript as a server** (revision 2026-12-17, #44): Node's own `node:http`, no framework. Node runs the `.ts` files directly; `tsc` only checks them, in the build. The runtime dependencies are the validator (Ajv and ajv-formats), the token library (ADR 0007) and the driver (ADR 0002). The validator is a deliberate exception to S4's criterion: it is the one way TypeScript checks what it receives, and it reads the contract rather than generated code.

**Rust as a server** (revision 2026-12-19, #44): axum 0.8, the gateway's framework. The types come from typify, with the settings above unchanged. **Every request body and every query is checked against `contract.json` at runtime** with the `jsonschema` crate (0.37, no default features, so it fetches no remote `$ref`s), compiled once at start, before serde gives it a generated type. As in TypeScript, the schema is the check and can't drift from the contract; the generated types are the shape. typify's types alone are not enough: they check string lengths and patterns (as newtypes), but not number ranges, so `{"latitude": 1000}` decodes into a valid `NewPlace`.

**Committed copies.** The generated code is committed, for editors and review. Builds never use it. CI runs `tools/contracts/check.sh`, which validates every contract, regenerates each service's types and fails on any difference. A service generates types when its Dockerfile has a `gen-out` stage, from `contracts/<service>`.

**Compatibility.**
- Schemas stay open: no `additionalProperties: false`. Readers ignore fields they don't know.
- Adding an optional field is the one compatible change. Every other change is breaking, and is meant to fail a build. S4 tried four kinds (below); others, such as a new enum value, were not tried.

**Rules per language,** for the per-service checklist beside ADR 0007's auth items:
1. **Go services that produce contract types run exhaustruct on them,** so a new required field fails the lint instead of going out as a zero value. exhaustruct 4.0.0 is rebuilt with `golang.org/x/tools` 0.54.0, since the 0.35.0 it pins can't read Go 1.27's package data. Its command also ignores `-i` and `-e`: it compiles the patterns before parsing the flags, so it checks every struct literal, not only the contract's. A service's lint stage builds a small `main` that passes the pattern through the analyzer's `Config` instead (`services/whoami/Dockerfile`).
2. **Go handlers refuse a body of `null` themselves.** Not built in S4; built in Go's helper package as `DecodeJSON` (#38).
3. **TypeScript services validate every request body at runtime** against the contract's JSON Schema, with Ajv (`Ajv2020`, strict, with ajv-formats), before giving it a generated type. The schema is `contract.json` itself, loaded at start, so the check and the types can't drift. Ajv neither coerces types, fills defaults nor removes fields, so schemas stay open. `null`, an empty body, two values and text that isn't JSON are refused before it, as Go's `DecodeJSON` does. A response from another service is unchecked JSON too: `await response.json() as Manifest` is a cast, not a check.
4. **Rust services check every request body and query against the contract's JSON Schema at runtime,** with `jsonschema` (draft 2020-12), before serde types it. An empty body, `null`, two values and text that isn't JSON are refused before it. A query is read parameter by parameter as the type its schema gives (`number`, `integer`, `boolean`, `string`), a parameter given twice is refused, and parameters the schema doesn't declare are ignored, as unknown fields are.
5. **Rust services enable serde_json's `float_roundtrip`.** Without it serde_json reads some decimals to a neighboring double: `0.9999999999999999` became `1.0`, so a body just under `minimum: 1` passed the check and was saved. The conformance suite caught it.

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

**Rust as a server** (spike `spikes/quakes`, 2026-12-18, Oracle Free): a quakes-like contract (public `GET /quakes` with six query filters, optional fields, coordinates as numbers; signed-in `GET` and `POST /places`) served by axum passed the conformance suite with two additions in the spike, `type: number` in bodies and query parameters: 109 of 109 checks (47 token checks, 27 bodies, 32 queries, 2 answers for a new user, 1 public read; 5 skipped, as the contract has no path parameters or conditional writes). With the runtime check off (`SKIP_SCHEMA_CHECK=1`, a mutation), 17 checks failed, every number range in a body or a query: `latitude` just past 90 was saved and answered 201, and `limit=501` answered 200.

**The conformance suite against whoami** (#37, 2026-12-13): every check passed. Broken on purpose, whoami failed it when it sent an empty list as `null` (5 failures). It still passed when it let a `null` body through: whoami's `NewNote` refuses `null` anyway, because the generated decoder turns it into an empty `text`, which `minLength` refuses. A contract like that can't show whether the service refuses `null` on purpose; the service's own unit tests have to.

## Consequences

- **Go** checks what it decodes, but its generated decoder parses each message twice: into a map for the required-field checks, then into the struct. exhaustruct requires every field in each contract struct literal, optional ones too.
- **Rust** checks what it receives with `jsonschema` against the contract (rule 4), then decodes it with serde. Runtime dependencies beyond `serde` and `serde_json`: `jsonschema` (103 of the build's 300 crates are under it, many shared), and `regress`, which typify's generated code uses to check `pattern`s. The image is 69.8 MB uncompressed, 15.9 MB compressed, the binary 10.7 MB.
- typify makes one newtype per constrained string, even when two shapes' constraints are equal (`NewPlaceName`, `PlaceName`): moving a value between shapes needs a `try_from`.
- **TypeScript** checks what it receives with Ajv against the contract (rule 3). That is a runtime dependency, about 1 MB with its four dependencies.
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
- **Whether a TypeScript service at a trust boundary needs a runtime validator.** *Decided (revision 2026-12-17, #48):* yes, rule 3.
