# Keycloak (ADR 0004): the stock image, pinned by index digest, plus Oracle's
# JDBC driver and its character-set support. No custom code. The driver
# version is the one Keycloak names in its own pom.xml (oracle-jdbc.version);
# the jars are pinned by SHA-256, checked against Maven Central's published
# .sha256.
FROM quay.io/keycloak/keycloak:26.8.2@sha256:8671e6d0c04be1cbad611282a4f01180c548af08a2b028686b00245e90c24406

ADD --chown=keycloak:keycloak --chmod=644 \
    --checksum=sha256:96010f27fce64c285f9d1aab8f96357b8e00c49c9ad041ecf140c9d7d27eb3fb \
    https://repo1.maven.org/maven2/com/oracle/database/jdbc/ojdbc17/23.26.2.0.0/ojdbc17-23.26.2.0.0.jar \
    /opt/keycloak/providers/ojdbc17.jar
ADD --chown=keycloak:keycloak --chmod=644 \
    --checksum=sha256:d0ed0aadf7e319ee8f313a85436919eb75f1012cc20f97d384e72adfbecfe3bd \
    https://repo1.maven.org/maven2/com/oracle/database/nls/orai18n/23.26.2.0.0/orai18n-23.26.2.0.0.jar \
    /opt/keycloak/providers/orai18n.jar

# Build-time options: Oracle; one instance, so no clustering (and no
# jdbc-ping table); health and metrics on the management port, 9000.
ENV KC_DB=oracle \
    KC_CACHE=local \
    KC_HEALTH_ENABLED=true \
    KC_METRICS_ENABLED=true
RUN /opt/keycloak/bin/kc.sh build

# The owner run (ADR 0004), a deploy step: start as the schema's owner with
# migration-strategy=update, wait until ready, stop.
COPY --chown=keycloak:keycloak --chmod=755 owner-run.sh file-env.sh /opt/keycloak/bin/
# Secrets arrive as files (ADR 0013): file-env.sh reads each <NAME>_FILE
# under /run/secrets/ into <NAME>, then starts Keycloak. The owner run starts
# through it too (compose.yaml).
ENTRYPOINT ["/opt/keycloak/bin/file-env.sh", "/opt/keycloak/bin/kc.sh"]

# Memory bounded by configuration, not by the container limit (ADR 0004).
ENV JAVA_OPTS_KC_HEAP="-Xms256m -Xmx512m" \
    MALLOC_ARENA_MAX=2
