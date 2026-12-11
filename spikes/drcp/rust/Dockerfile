FROM rust:1.100-slim-trixie AS build
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY src ./src
RUN cargo build --release
FROM gcr.io/distroless/cc-debian13:nonroot
COPY --from=build /src/target/release/svc-rust /drcp
ENTRYPOINT ["/drcp"]
