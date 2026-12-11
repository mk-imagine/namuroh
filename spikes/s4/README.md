# S4 — Contracts and generated types (spike, throwaway)

> **Archived.** This spike's code is under the tag `archive/spike-s4` (`git checkout archive/spike-s4`), and isn't reused in v2. The Run steps below need that checkout.

See `docs/PHASE_0_SPIKES.md`, S4. Not carried into Phase 1.

**Status (2026-12-10):** passes, locally.
- One contract keeps Go, Rust, TypeScript and Python in sync.
- Each language's build fails on a breaking change; one gap needs a Go lint.
- A check catches generated code that has fallen out of date.
- No generated code needs more at runtime than a JSON library, though Rust needs a small generator program of its own to manage it.

## Run (local only)

```sh
./run.sh   # everything, in Docker; results in out/results.txt (about a minute once images are cached)
```

The other scripts:
- `./check-generated.sh [contract-dir]` checks that the committed generated code matches the contract. `--write` updates it.
- `./breaking.sh` builds every language against each breaking change.
- `mutate.py <change> <dir>` writes a changed copy of the contract, for these tests.

## Layout

- **`contract/`:**
  - `contract.json` holds the shared shapes, as JSON Schema 2020-12, all under `$defs`: `Manifest`, `Heartbeat`, `Status`, `HeartbeatAck`, `Error`. They follow v1's leaf manifest and heartbeat.
  - `openapi.yaml` (OpenAPI 3.1) describes `GET /manifest` and `POST /heartbeat`, and points at those shapes with `$ref`.
- **Per language, a Dockerfile** whose `gen` stage runs the pinned generator on the contract, which comes in as the named build context `contract`. The `build` stage then compiles or type-checks the code against the fresh types. The committed copies are for editors and review. Builds never use them, and `check-generated.sh` keeps them honest.
  - **`go/`:** the service, plain `net/http`. Generator: go-jsonschema 0.24.1. A `lint` stage runs exhaustruct on the contract types.
  - **`rust/`:** a caller, using ureq for HTTP. Generator: typify 0.10.2, through a small program of its own in `rust/gen/` (see the findings).
  - **`ts/`:** a caller. Node 24 runs the `.ts` file directly, and tsc 7.0.2 checks it. Generator: json-schema-to-typescript 16.0.0.
  - **`py/`:** a caller, using urllib and msgspec 0.23.0. It type-checks with `mypy --strict`. Generator: datamodel-code-generator 0.111.0, emitting `msgspec.Struct` classes.
- **Generator toolchains are locked whole:**
  - `ts/tools/package-lock.json`;
  - `py/tools/requirements.txt`, frozen from `requirements.in`;
  - `rust/gen/Cargo.lock`;
  - Go's modules through `go install …@version`.

## Results (2026-12-10, Mac arm64, Docker)

| Pass item | Result |
|---|---|
| A Go service exchanges requests with Rust, TypeScript and Python callers, all using the generated types (step 3) | Each caller decodes `GET /manifest` and sends a `POST /heartbeat` built from its generated `Heartbeat`, then decodes the `HeartbeatAck` |
| A breaking change fails each language's build or tests (step 4) | See the table below. Every change that can break a language fails its build. The one gap, a new required field in a response, fails only through the Go lint |
| A check fails when generated code is out of date (step 5) | `check-generated.sh` passes with the contract as committed. After an optional field is added without regenerating, it reports all four languages stale and exits 1 |
| No generator adds a runtime dependency beyond a JSON library | The generated code needs only:<br>- Go: `encoding/json`, `fmt`, `reflect`, `time`, all standard library<br>- Rust: `serde` and `serde_json`<br>- TypeScript: nothing; the types are erased<br>- Python: `msgspec` (a JSON library), `enum` and `typing`<br>Rust gets there only through its own generator program: `cargo typify` would add `uuid` and `chrono` |

**Breaking changes.** Each language's unchanged code was built against types regenerated from a changed contract.

| Change | Go (service) | Rust | TypeScript | Python |
|---|---|---|---|---|
| A field renamed (`Heartbeat.service_id` → `service`) | fails: `hb.ServiceId undefined` | fails: E0560, no field `service_id` | fails: TS2561, did you mean `service`? | fails: unexpected keyword argument |
| A new required field in a request (`Heartbeat.region`) | builds. It only reads heartbeats, and its decoder refuses any without `region` | fails: E0063, missing field `region` | fails: TS2741, property `region` is missing | fails: missing argument `region` |
| A new required field in a response (`Manifest.owner`) | **builds**, and sends `"owner": ""`. **The lint fails:** `contract.Manifest is missing field Owner` | builds | builds | builds |
| A field's type changed (`ttl_seconds` integer → string) | fails: can't use 60 as a string | fails: E0061 | fails: TS2365, `>=` on string and number | fails: unsupported operand types |

**Also checked:**
- **The contract files are valid.** `openapi-spec-validator` 0.9.0 accepts `openapi.yaml`. A misspelled `$ref` target fails it: "'/$defs/Manifst' does not exist". `contract.json` passes the JSON Schema 2020-12 meta-schema.
- **Go's generated decoder refuses heartbeats with:**
  - a required field missing: 400, "field instance_id in Heartbeat: required";
  - a status outside the enum;
  - `load` above its maximum;
  - a `sent_at` that isn't a date-time.
- **Generation is repeatable.** Two fresh runs gave byte-identical output in all four languages.

### Findings

- **JSON Schema is the source, not OpenAPI.**
  - Every language has a types-only generator for JSON Schema. Rust has none for OpenAPI: progenitor generates a whole client, on reqwest.
  - So the shapes live in JSON Schema, and OpenAPI 3.1, whose schemas are JSON Schema 2020-12, describes the endpoints and points at them.
  - The services' own HTTP code is written by hand against the types.
- **Rust needs its own generator program.** `cargo typify` maps `format: uuid` to `uuid::Uuid` and `format: date-time` to `chrono::DateTime`, two extra runtime crates, and its command line can't change that.
  - The typify library can: a conversion matches a whole schema, descriptions ignored. `rust/gen/` is `cargo typify`'s own code, about 40 lines, with `uuid`, `date-time`, `date` and `uri` strings mapped to `String`.
  - The cost: Rust code now formats and checks those strings itself, or adds chrono where it needs real times.
  - typify also formats with rustfmt, which the slim Rust image leaves out.
- **Go's generated decoder accepts a body of `null`.** Its required-field checks run only when the body isn't null, so `null` decodes to a heartbeat with every field empty, and the service answered 200.
  - Every Go handler has to refuse a null body itself.
  - Worth reporting to go-jsonschema.
  - The decoder also parses each message twice: into a map for the required-field checks, then into the struct.
- **Go can't see a new required field it produces.** Go fills a missing struct field with its zero value, so a new required field in a response still builds, and goes out empty.
  - The exhaustruct lint catches it, but it requires every field in each contract struct literal, optional ones too.
  - exhaustruct 4.0.0 pins `golang.org/x/tools` 0.35.0, which can't read Go 1.27's package data ("package without types"), so the Dockerfile rebuilds it with x/tools 0.54.0.
- **TypeScript checks nothing at runtime.** `await response.json() as Manifest` is a cast: whatever arrives is trusted. Rust (serde), Python (msgspec) and Go (the generated decoder) all check what they decode. Runtime checks in TypeScript would need a validator, which is a runtime dependency.
- **Keep schemas open.**
  - With no `additionalProperties`, every reader ignored a field it didn't know (a newer service's `owner_team`), so adding an optional field is a compatible change.
  - With `additionalProperties: false` the languages disagree:
    - typify adds `deny_unknown_fields`, so Rust refused the newer manifest;
    - go-jsonschema generated identical code for open and closed schemas;
    - datamodel-code-generator didn't make msgspec forbid unknown fields;
    - TypeScript can't check.

  Closed schemas would make every new field a breaking change for Rust readers only.
- **Pin each generator's whole toolchain, not just the generator.**
  - json-schema-to-typescript formats with prettier, datamodel-code-generator with black and isort, and typify with rustfmt.
  - If any of them floats, the generated code changes on its own, and the out-of-date check fails for no reason.
  - So the toolchains are locked: npm, frozen pip requirements, the generator's `Cargo.lock`, and rustfmt from the pinned Rust image.
- **Smaller points:**
  - TypeScript's generated `Error` interface shadows JavaScript's own `Error` in any module that imports it, so it's imported under another name.
  - go-jsonschema names fields `Id`, `ServiceId` and `BaseUrl`, not Go's `ID`, `ServiceID` and `BaseURL`. Its `--capitalization` option should fix that (not tried).
  - typify turns an integer with a minimum of 1 into `NonZeroU64`.
  - datamodel-code-generator marks absent optional fields `UNSET`.
- **The scripts are written for bash 3.2,** the version macOS ships: no associative arrays.

### Sizes

| | Image | Tool image (build only), built from scratch |
|---|---|---|
| Go service (distroless static) | 12.1 MB | 1.13 GB, 19 s |
| Rust caller (distroless cc) | 39.8 MB | 865 MB, 42 s |
| TypeScript caller (Node 24 slim) | 261 MB | 323 MB, 4 s |
| Python caller (Python 3.14 slim) | 191 MB | 326 MB, 15 s |

The build times were measured with download caches warm, so they are mostly compile time.

## For the ADR (contract format and generators)

- **Format:**
  - The shapes are JSON Schema 2020-12, in one file, each under `$defs`.
  - The endpoints are OpenAPI 3.1, pointing at those shapes.
  - Both are validated in CI, which also catches broken references.
- **Generators:**

  | Language | Generator | Settings |
  |---|---|---|
  | Go | go-jsonschema | |
  | Rust | typify, through a small program | Formats become `String` |
  | TypeScript | json-schema-to-typescript | `--additionalProperties false`, so object literals are closed |
  | Python | datamodel-code-generator | Emits `msgspec.Struct` |

  Each is pinned with its whole toolchain, and runs at build time inside Docker.
- **Committed copies** of the generated code are kept for editors and review. CI runs `check-generated.sh`.
- **Compatibility:**
  - Schemas stay open, and readers ignore fields they don't know.
  - Adding an optional field is the compatible change; anything else breaks builds, on purpose.
- **Per language:**
  - Go producers run exhaustruct on contract types.
  - Go handlers refuse a null body.
  - TypeScript treats incoming JSON as unchecked.

## Not yet done

- Shapes split across several schema files with `$ref` between them, such as one file per service.
- Unions (`oneOf`), nullable fields, maps and recursive types.
- Rust or TypeScript as the server.
- Rolling out a breaking change across services that deploy separately: versioning (`Manifest.version`) and running old and new side by side.
