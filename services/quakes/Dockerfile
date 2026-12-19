# Quake watch (Phase 2, Stage 3), Rust's first service. Build context: this
# folder, with contracts/quakes as the named context "contract" (ADR 0012).
# Stages:
#   tools, gen, gen-out  the contract's types, from typify 0.10.2 through gen/
#                        (ADR 0008's Rust settings); the contracts check
#                        (tools/contracts/check.sh) compares them with the
#                        committed src/contract.rs
#   src        the crates, fetched from the lockfile, and the service's code
#              with freshly generated types, never the committed copy
#   test       rustfmt, clippy with warnings as errors, and the unit tests
#   test-db    the database tests (tests/db.rs), run by test-db.sh
#   build, then the last (default) stage: the service, distroless, non-root
# Only the src stage's files go into the service: tests/ and testdata/ are
# the test stages' alone, so changing them changes no release image.
FROM rust:1.100-slim-trixie@sha256:391b75c3f92c9be38199a8c5b93a4e05394f1b33e288aac99f327706f918a578 AS tools
RUN rustup component add rustfmt
WORKDIR /tools
COPY gen/Cargo.toml gen/Cargo.lock ./
COPY gen/src ./src
RUN --mount=type=cache,target=/usr/local/cargo/registry --mount=type=cache,target=/tools/target \
    cargo build --release --locked && cp target/release/quakes-gen /usr/local/bin/

FROM tools AS gen
COPY --from=contract contract.json /contract/contract.json
RUN mkdir -p /gen/src && quakes-gen /contract/contract.json /gen/src/contract.rs

FROM scratch AS gen-out
COPY --from=gen /gen/ /

FROM rust:1.100-slim-trixie@sha256:391b75c3f92c9be38199a8c5b93a4e05394f1b33e288aac99f327706f918a578 AS src
RUN rustup component add clippy rustfmt
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
RUN mkdir src && echo 'fn main() {}' > src/main.rs \
 && cargo fetch --locked && rm -rf src
COPY src/ src/
COPY feed.schema.json ./
COPY --from=contract contract.json contract/contract.json
COPY --from=gen /gen/src/contract.rs src/contract.rs

FROM src AS test
COPY tests/ tests/
COPY testdata/ testdata/
RUN --mount=type=cache,target=/usr/local/cargo/registry --mount=type=cache,target=/src/target \
    cargo fmt --check \
 && cargo clippy --locked --all-targets -- -D warnings \
 && cargo test --locked

# The database tests, built once here and run by test-db.sh against Oracle
# Free with the migrations applied. They're #[ignore]d in the test stage,
# which has no database.
FROM test AS test-db-build
RUN --mount=type=cache,target=/usr/local/cargo/registry --mount=type=cache,target=/src/target \
    bin="$(cargo test --locked --no-run --test db 2>&1 | sed -n 's/.*Executable tests\/db\.rs (\(.*\))$/\1/p')" \
 && [ -n "$bin" ] && cp "$bin" /test-db

FROM gcr.io/distroless/cc-debian13:nonroot@sha256:147226966a55b5d45e282d5c504872f2b0abcc2ef2a3a7eba44f8e175f872bdd AS test-db
COPY --from=test-db-build /test-db /test-db
ENTRYPOINT ["/test-db", "--ignored", "--test-threads=1", "--nocapture"]

FROM src AS build
RUN --mount=type=cache,target=/usr/local/cargo/registry --mount=type=cache,target=/src/target \
    cargo build --locked --release && cp target/release/quakes /quakes

# One binary on distroless cc (glibc), as a non-root user. It listens on
# 8080, and on 127.0.0.1:8081 for its own probes: `quakes healthcheck` is its
# container health check, `quakes feed-status` the hourly staleness check's
# question (deploy/deployer/backup-age.sh).
FROM gcr.io/distroless/cc-debian13:nonroot@sha256:147226966a55b5d45e282d5c504872f2b0abcc2ef2a3a7eba44f8e175f872bdd AS runtime
COPY --from=build /quakes /quakes
EXPOSE 8080
ENTRYPOINT ["/quakes"]
