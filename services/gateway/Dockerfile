# The gateway (ADR 0006). Build context: this folder. Stages:
#   deps        the crates, fetched from the lockfile
#   test-deps   the crates compiled for clippy and the tests
#   build-deps  the crates compiled for the release
#   src         the gateway's code
#   checks      rustfmt, clippy with warnings as errors, and the unit tests
#   test        the checks' one empty file: CI's and the README's target
#   build, then the last (default) stage: the service, distroless, non-root
# Cargo's target folder is never a cache mount (#281). Cargo tells a fresh
# build by file times, and a cache mount is one folder shared by every build
# on the machine, so a build could ship a binary made from another
# checkout's code. The crates are compiled in layers instead, against a stub
# main.rs, so Docker's cache keeps them by the manifests' content; the
# stub's own build is cleaned away, so the gateway itself is compiled from
# its code in every build that changes it. Nor is Cargo's registry a cache
# mount: builds running at once unpack crates into it, and Cargo's lock for
# it is outside the mount, so two builds can unpack the same crate together
# and fail. The deps stage fetches the crates into its own layer instead.
FROM rust:1.101-slim-trixie@sha256:80ef3a39857119e38e07dec5b547e64e0834a0454a94786fd3b4addf82d18f97 AS deps
RUN rustup component add clippy rustfmt
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
RUN mkdir src && echo 'fn main() {}' > src/main.rs \
 && cargo fetch --locked

FROM deps AS test-deps
RUN cargo clippy --locked --all-targets -- -D warnings \
 && cargo test --locked --no-run \
 && cargo clean --package gateway && rm -rf src

FROM deps AS build-deps
RUN cargo build --locked --release \
 && cargo clean --release --package gateway && rm -rf src

FROM scratch AS src
COPY src/ /src/src/
COPY testdata/ /src/testdata/

FROM test-deps AS checks
COPY --from=src /src/ ./
RUN cargo fmt --check \
 && cargo clippy --locked --all-targets -- -D warnings \
 && cargo test --locked \
 && touch /checked

# What `docker build --target test` builds: the checks above, and an image of
# their one empty file. The compiled crates stay in the build cache, so the
# image store never takes a copy of them.
FROM scratch AS test
COPY --from=checks /checked /

FROM build-deps AS build
COPY --from=src /src/ ./
RUN cargo build --locked --release && cp target/release/gateway /gateway

# One static-ish binary on distroless cc (glibc), as a non-root user. It
# listens on 8000; `gateway healthcheck` is its container health check.
FROM gcr.io/distroless/cc-debian13:nonroot@sha256:147226966a55b5d45e282d5c504872f2b0abcc2ef2a3a7eba44f8e175f872bdd AS runtime
COPY --from=build /gateway /gateway
EXPOSE 8000
ENTRYPOINT ["/gateway"]
