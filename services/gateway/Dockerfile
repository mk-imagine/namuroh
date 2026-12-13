# The gateway (ADR 0006). Build context: this folder. Stages:
#   test   rustfmt, clippy with warnings as errors, and the unit tests
#   build, then the last (default) stage: the service, distroless, non-root
FROM rust:1.100-slim-trixie@sha256:391b75c3f92c9be38199a8c5b93a4e05394f1b33e288aac99f327706f918a578 AS src
RUN rustup component add clippy rustfmt
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
RUN mkdir src && echo 'fn main() {}' > src/main.rs \
 && cargo fetch --locked && rm -rf src
COPY src/ src/
COPY testdata/ testdata/

FROM src AS test
RUN --mount=type=cache,target=/usr/local/cargo/registry --mount=type=cache,target=/src/target \
    cargo fmt --check \
 && cargo clippy --locked --all-targets -- -D warnings \
 && cargo test --locked

FROM src AS build
RUN --mount=type=cache,target=/usr/local/cargo/registry --mount=type=cache,target=/src/target \
    cargo build --locked --release && cp target/release/gateway /gateway

# One static-ish binary on distroless cc (glibc), as a non-root user. It
# listens on 8000; `gateway healthcheck` is its container health check.
FROM gcr.io/distroless/cc-debian13:nonroot@sha256:147226966a55b5d45e282d5c504872f2b0abcc2ef2a3a7eba44f8e175f872bdd AS runtime
COPY --from=build /gateway /gateway
EXPOSE 8000
ENTRYPOINT ["/gateway"]
