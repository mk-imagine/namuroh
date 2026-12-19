# The quakes spike (Stage 3's unknowns). Build context: this folder, with the
# spike's contract as the named context "contract" (ADR 0012's pattern):
#   docker build --build-context contract=contract .
# Stages:
#   tools, gen, gen-out  typify 0.10.2 through gen/ (ADR 0008's Rust settings)
#   src     the crates, fetched from the lockfile
#   test    rustfmt, clippy with warnings as errors, and the unit tests
#   build, then the last (default) stage: the service, distroless, non-root
FROM rust:1.100-slim-trixie@sha256:391b75c3f92c9be38199a8c5b93a4e05394f1b33e288aac99f327706f918a578 AS tools
RUN rustup component add rustfmt
WORKDIR /tools
COPY gen/Cargo.toml gen/Cargo.lock ./
COPY gen/src ./src
RUN --mount=type=cache,target=/usr/local/cargo/registry --mount=type=cache,target=/tools/target \
    cargo build --release --locked && cp target/release/quakes-gen /usr/local/bin/

FROM tools AS gen
COPY --from=contract contract.json /contract/contract.json
RUN mkdir -p /gen && quakes-gen /contract/contract.json /gen/contract.rs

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
COPY testdata/ testdata/
COPY --from=contract contract.json contract/contract.json
# Never the committed copy (ADR 0008).
COPY --from=gen /gen/contract.rs src/contract.rs

FROM src AS test
RUN --mount=type=cache,target=/usr/local/cargo/registry --mount=type=cache,target=/src/target \
    cargo fmt --check \
 && cargo clippy --locked --all-targets -- -D warnings \
 && cargo test --locked

FROM src AS build
RUN --mount=type=cache,target=/usr/local/cargo/registry --mount=type=cache,target=/src/target \
    cargo build --locked --release && cp target/release/quakes-spike /quakes

FROM gcr.io/distroless/cc-debian13:nonroot@sha256:147226966a55b5d45e282d5c504872f2b0abcc2ef2a3a7eba44f8e175f872bdd AS runtime
COPY --from=build /quakes /quakes
EXPOSE 8080
ENTRYPOINT ["/quakes"]
