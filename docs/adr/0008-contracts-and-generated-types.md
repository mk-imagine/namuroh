# ADR 0008: Contract format and generated types

**Status:** Accepted (2026-12-11). Proposed 2026-12-10.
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
| Go | go-jsonschema 0.24.1 | `--package contract --tags json` |
| Rust | typify 0.10.2, through the program in `rust/gen/` | `uuid`, `date-time`, `date` and `uri` strings become `String` |
| TypeScript | json-schema-to-typescript 16.0.0 | `--additionalProperties false`, `--unreachableDefinitions` |
| Python | datamodel-code-generator 0.111.0 | Emits `msgspec.Struct` |

- `rust/gen/` is `cargo typify`'s own code, about 40 lines, with that mapping added. `cargo typify` would add `uuid` and `chrono` at runtime, and its command line can't change that.
- TypeScript's `--additionalProperties false` closes the shapes' generated interfaces, so a typo in an object literal fails the type check. It changes the TypeScript types, not the schemas. `--unreachableDefinitions` generates the `$defs`, which the root schema doesn't refer to.
- **Generation runs at build time, in Docker.** Each Dockerfile's `gen` stage generates the types, and its `build` stage compiles or type-checks against them.
- **Each generator's whole toolchain is locked,** because formatters shape the output: prettier, black and isort, and rustfmt. The locks are an npm lockfile, frozen pip requirements, the generator's `Cargo.lock`, rustfmt from the pinned Rust image, and `go install …@version`.

**Committed copies.** The generated code is committed, for editors and review. Builds never use it. CI runs `check-generated.sh`, which regenerates every language and fails on any difference.

**Compatibility.**
- Schemas stay open: no `additionalProperties: false`. Readers ignore fields they don't know.
- Adding an optional field is the one compatible change. Every other change is breaking, and is meant to fail a build. S4 tried four kinds (below); others, such as a new enum value, were not tried.

**Rules per language,** for the per-service checklist beside ADR 0007's auth items:
1. **Go services that produce contract types run exhaustruct on them,** so a new required field fails the lint instead of going out as a zero value. exhaustruct 4.0.0 is rebuilt with `golang.org/x/tools` 0.54.0, since the 0.35.0 it pins can't read Go 1.27's package data.
2. **Go handlers refuse a body of `null` themselves.** Not built in S4.
3. **TypeScript treats incoming JSON as unchecked.** `await response.json() as Manifest` is a cast, not a check.

**Where the rules live** (proposed, not built in S4):
- **One conformance suite for every service,** whatever its language. It's a black-box HTTP test run in CI, and covers S4's body checks (`null`, missing fields, out-of-range values) and ADR 0007's token checks. It is the one place the rules are checked across languages, and it sits outside the request path.
- **A small helper package per language,** shared by that language's services. Each holds decoding that refuses `null`, ADR 0007's token check and the error shape, so each rule is written once per language, not once per service.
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
- With open schemas, every reader ignored a field it didn't know (a newer service's `owner_team`). With `additionalProperties: false`, only Rust refused the newer manifest: typify added `deny_unknown_fields`, go-jsonschema generated identical code for open and closed schemas, datamodel-code-generator didn't make msgspec forbid unknown fields, and TypeScript can't check. Closed schemas would make every new field a breaking change for Rust readers only.

## Consequences

- **Go** checks what it decodes, but its generated decoder parses each message twice: into a map for the required-field checks, then into the struct. exhaustruct requires every field in each contract struct literal, optional ones too.
- **Rust** checks what it decodes (serde), but formats and checks its own UUIDs, dates, times and URIs, or adds chrono where it needs real times.
- **TypeScript** gets compile-time checks only. Runtime checks would need a validator, which is a runtime dependency.
- **Python** checks what it decodes (msgspec).
- **Upgrading a generator or formatter** changes the generated code, so the committed copies are regenerated with it (`check-generated.sh --write`).
- **Sizes.** Tool images are for builds only. Their times are from scratch with download caches warm, so mostly compile time:

| | Runtime image | Tool image, build time |
|---|---|---|
| Go service (distroless static) | 12.1 MB | 1.13 GB, 19 s |
| Rust caller (distroless cc) | 39.8 MB | 865 MB, 42 s |
| TypeScript caller (Node 24 slim) | 261 MB | 323 MB, 4 s |
| Python caller (Python 3.14 slim) | 191 MB | 326 MB, 15 s |

## Open for Phase 1

- **Generator images pinned by digest,** as ADR 0004 pins Keycloak. They're pinned by tag in S4, and rustfmt and Go's formatter come from them, so a re-pushed tag could change the generated code.
- **Several schema files,** such as one per service, with `$ref` between them. Not tried.
- **Unions (`oneOf`), nullable fields, maps and recursive types.** Not tried.
- **Rust or TypeScript as a server.** In S4 both ran only as callers.
- **Rolling out a breaking change across services that deploy separately:** versioning (`Manifest.version`), and running old and new side by side.
- **go-jsonschema's `--capitalization`,** so Go fields read `ID`, `ServiceID` and `BaseURL`, not `Id`, `ServiceId` and `BaseUrl`. Not tried.
- **Reporting the null-body behavior** to go-jsonschema.
- **Whether a TypeScript service at a trust boundary needs a runtime validator.**
