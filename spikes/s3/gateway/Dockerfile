# S3 gateway (Rust/Axum). Throwaway.
FROM rust:1.100-slim-trixie AS build
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
# Build the dependencies alone first, so code changes don't rebuild them.
RUN mkdir src && echo 'fn main() {}' > src/main.rs && cargo build --release --locked && rm -rf src
COPY src src
RUN touch src/main.rs && cargo build --release --locked

FROM gcr.io/distroless/cc-debian13:nonroot
COPY --from=build /src/target/release/gateway /gateway
EXPOSE 8000
ENTRYPOINT ["/gateway"]
