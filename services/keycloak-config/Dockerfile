# keycloak-config-cli (#20, ADR 0004): applies a realm file to a running
# Keycloak, creating the realm or changing it to match. The stock image,
# pinned by digest; its tag names the Keycloak release it was tested against,
# which should follow services/keycloak's.
FROM adorsys/keycloak-config-cli:6.6.0-26.8.1@sha256:1fafe0823820981c5d33d0e7682a27a817f4a178ab6933387a5c2fca366f92f2

# Secrets arrive as files (ADR 0013): Keycloak's file-env.sh, from the build
# context `keycloak` (services/keycloak), reads each <NAME>_FILE under
# /run/secrets/ into <NAME>, then runs the base image's own entrypoint,
# copied here as it stands. Keycloak's test (services/keycloak/test.sh) runs
# this image, so a base image that changes its entrypoint shows up there.
COPY --from=keycloak --chmod=755 file-env.sh /usr/local/bin/file-env.sh
# Production's realm file, in the image (#92): production mounts no host
# folders. The local stack mounts its own realm over /config.
COPY --from=keycloak realm/production/ /config/
ENTRYPOINT ["/usr/local/bin/file-env.sh", "/__cacert_entrypoint.sh", "sh", "-c", "exec java -Dpolyglot.engine.userResourceCache=/tmp/graalvm ${JAVA_OPTS:-} -jar /app/keycloak-config-cli.jar \"$@\"", "--"]
