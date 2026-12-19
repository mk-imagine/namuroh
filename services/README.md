# services

One folder per container image, such as `app`, `gateway`, `keycloak`, `pages`, `quakes` and `whoami`; `app` builds two, the app's server and its renderer (`app-render`, the Dockerfile's `render` target, ADR 0019), released together. Each holds its Dockerfile, its code, and its committed generated types; the app generates its types from each contract it calls at build time, without committing them (ADR 0018). CI rebuilds an image when its folder, or a contract or library it uses, changes. Layout: ADR 0012.

A new service also adds its folder to `.github/dependabot.yml`, for its Dockerfile and its own manifest (`go.mod`, `Cargo.toml`, …); CI's `dependabot` job fails until it does (ADR 0016). Its CI job's paths include its folder, so a Dependabot PR that changes only its manifest and lock file still runs its tests, the database tests included. A Rust service that pins `oracledb` (ADR 0002) runs its database tests against Oracle Free in that job, as whoami's `test-db.sh` does.
