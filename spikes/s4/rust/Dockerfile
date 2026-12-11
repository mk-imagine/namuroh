# syntax=docker/dockerfile:1
# Build context: this folder. Named context "contract": the contract folder.
FROM rust:1.100-slim-trixie AS tools
# typify formats its output with rustfmt, which the slim image leaves out.
RUN rustup component add rustfmt
WORKDIR /tools
COPY gen/Cargo.toml gen/Cargo.lock ./
COPY gen/src ./src
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/tools/target \
    cargo build --release --locked && cp target/release/s4-rust-gen /usr/local/bin/

FROM tools AS gen
COPY --from=contract . /contract
RUN mkdir -p /gen && s4-rust-gen /contract/contract.json /gen/contract.rs

FROM scratch AS gen-out
COPY --from=gen /gen/ /

FROM rust:1.100-slim-trixie AS build
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY src/main.rs src/main.rs
COPY --from=gen /gen/contract.rs src/contract.rs
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/src/target \
    cargo build --release --locked && cp target/release/caller-rust /caller

FROM gcr.io/distroless/cc-debian13:nonroot
COPY --from=build /caller /caller
ENTRYPOINT ["/caller"]
