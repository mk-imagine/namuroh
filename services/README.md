# services

One folder per container image, such as `gateway`, `keycloak` and `whoami`. Each holds its Dockerfile, its code, and its committed generated types. CI rebuilds an image when its folder, or a contract or library it uses, changes. Layout: ADR 0012.
