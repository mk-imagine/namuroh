# syntax=docker/dockerfile:1
# S2 add-on, throwaway: S2's Keycloak image plus namuroh's user provider,
# which checks a new user's random ID before the insert and draws another if
# it is taken. Bases pinned by index digest.
FROM quay.io/keycloak/keycloak:26.8.2@sha256:b12c63c23040beff917078db3d32acfefae21383dc96362cd4b47dd7a9e3ec43 AS keycloak

# Compile against the jars this exact server ships, so no Maven and no
# version drift. The server runs Java 21.
FROM eclipse-temurin:21-jdk@sha256:e96f80a2a47215f3bab2927bbdae032cbd0bee7a402a5efd0a6b55e8dc55771a AS plugin
COPY --from=keycloak /opt/keycloak/lib/lib /kc
COPY src /src
RUN javac --release 21 -Xlint:all,-options,-processing -Werror -cp '/kc/main/*:/kc/boot/*' -d /classes $(find /src -name '*.java') \
 && cp -r /src/META-INF /classes/ \
 && jar --create --file /namuroh-user-provider.jar -C /classes .

FROM keycloak
# The same drivers as ../keycloak/Dockerfile.
ADD --chown=keycloak:keycloak --chmod=644 \
    --checksum=sha256:96010f27fce64c285f9d1aab8f96357b8e00c49c9ad041ecf140c9d7d27eb3fb \
    https://repo1.maven.org/maven2/com/oracle/database/jdbc/ojdbc17/23.26.2.0.0/ojdbc17-23.26.2.0.0.jar \
    /opt/keycloak/providers/ojdbc17.jar
ADD --chown=keycloak:keycloak --chmod=644 \
    --checksum=sha256:d0ed0aadf7e319ee8f313a85436919eb75f1012cc20f97d384e72adfbecfe3bd \
    https://repo1.maven.org/maven2/com/oracle/database/nls/orai18n/23.26.2.0.0/orai18n-23.26.2.0.0.jar \
    /opt/keycloak/providers/orai18n.jar
COPY --from=plugin --chown=keycloak:keycloak --chmod=644 /namuroh-user-provider.jar /opt/keycloak/providers/
ENV KC_DB=oracle \
    KC_CACHE=local \
    KC_HEALTH_ENABLED=true \
    KC_METRICS_ENABLED=true
RUN /opt/keycloak/bin/kc.sh build --spi-user--provider=namuroh
