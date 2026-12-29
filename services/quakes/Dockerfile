# Quake watch (Phase 2, Stage 3), Rust's first service. Build context: this
# folder, with contracts/quakes as the named context "contract" (ADR 0012).
# Stages:
#   tools, gen, gen-out  the contract's types, from typify 0.11.0 through gen/
#                        (ADR 0008's Rust settings); the contracts check
#                        (tools/contracts/check.sh) compares them with the
#                        committed src/contract.rs
#   deps       the crates, fetched from the lockfile
#   test-deps  the crates compiled for clippy and the tests
#   build-deps the crates compiled for the release
#   src        the service's code with freshly generated types, never the
#              committed copy
#   checks     rustfmt, clippy with warnings as errors, and the unit tests
#   test       the checks' one empty file: CI's and the README's target
#   test-db    the database tests (tests/db.rs), run by test-db.sh
#   build, then the last (default) stage: the service, distroless, non-root
# Only the src stage's files go into the service: tests/ and testdata/ are
# the test stages' alone, so changing them changes no release image.
# Cargo's target folders are never cache mounts (#281). Cargo tells a fresh
# build by file times, and a cache mount is one folder shared by every build
# on the machine, so a build could ship a binary made from another
# checkout's code. The crates are compiled in layers instead, against a stub
# main.rs, so Docker's cache keeps them by the manifests' content; the
# stub's own build is cleaned away, so the service itself is compiled from
# its code in every build that changes it.
FROM rust:1.100-slim-trixie@sha256:bdf548b9314415469f081d13981d641e7720fb716ca288af2006993cdf8fd819 AS tools
RUN rustup component add rustfmt
WORKDIR /tools
COPY gen/Cargo.toml gen/Cargo.lock ./
COPY gen/src ./src
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    cargo build --release --locked && cp target/release/quakes-gen /usr/local/bin/ \
 && rm -rf target

FROM tools AS gen
COPY --from=contract contract.json /contract/contract.json
RUN mkdir -p /gen/src && quakes-gen /contract/contract.json /gen/src/contract.rs

FROM scratch AS gen-out
COPY --from=gen /gen/ /

FROM rust:1.100-slim-trixie@sha256:bdf548b9314415469f081d13981d641e7720fb716ca288af2006993cdf8fd819 AS deps
RUN rustup component add clippy rustfmt
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
RUN mkdir src && echo 'fn main() {}' > src/main.rs \
 && cargo fetch --locked

FROM deps AS test-deps
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    cargo clippy --locked --all-targets -- -D warnings \
 && cargo test --locked --no-run \
 && cargo clean --package quakes && rm -rf src

FROM deps AS build-deps
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    cargo build --locked --release \
 && cargo clean --release --package quakes && rm -rf src

FROM scratch AS src
COPY src/ /src/src/
COPY feed.schema.json /src/
COPY --from=contract contract.json /src/contract/contract.json
COPY --from=gen /gen/src/contract.rs /src/src/contract.rs

FROM test-deps AS checks
COPY --from=src /src/ ./
COPY tests/ tests/
COPY testdata/ testdata/
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    cargo fmt --check \
 && cargo clippy --locked --all-targets -- -D warnings \
 && cargo test --locked \
 && touch /checked

# What `docker build --target test` builds: the checks above, and an image of
# their one empty file. The compiled crates stay in the build cache, so the
# image store never takes a copy of them.
FROM scratch AS test
COPY --from=checks /checked /

# The database tests, built once here and run by test-db.sh against Oracle
# Free with the migrations applied. They're #[ignore]d in the checks stage,
# which has no database.
FROM checks AS test-db-build
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    bin="$(cargo test --locked --no-run --test db 2>&1 | sed -n 's/.*Executable tests\/db\.rs (\(.*\))$/\1/p')" \
 && [ -n "$bin" ] && cp "$bin" /test-db

FROM gcr.io/distroless/cc-debian13:nonroot@sha256:147226966a55b5d45e282d5c504872f2b0abcc2ef2a3a7eba44f8e175f872bdd AS test-db
COPY --from=test-db-build /test-db /test-db
ENTRYPOINT ["/test-db", "--ignored", "--test-threads=1", "--nocapture"]

FROM build-deps AS build
COPY --from=src /src/ ./
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    cargo build --locked --release && cp target/release/quakes /quakes

# One binary on distroless cc (glibc), as a non-root user. It listens on
# 8080, and on 127.0.0.1:8081 for its own probes: `quakes healthcheck` is its
# container health check, `quakes feed-status` the hourly staleness check's
# question (deploy/deployer/backup-age.sh).
FROM gcr.io/distroless/cc-debian13:nonroot@sha256:147226966a55b5d45e282d5c504872f2b0abcc2ef2a3a7eba44f8e175f872bdd AS runtime
COPY --from=build /quakes /quakes
EXPOSE 8080
ENTRYPOINT ["/quakes"]
