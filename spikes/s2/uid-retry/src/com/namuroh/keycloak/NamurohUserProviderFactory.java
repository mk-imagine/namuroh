package com.namuroh.keycloak;

import java.util.Arrays;
import java.util.List;
import java.util.Queue;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.function.Supplier;

import jakarta.persistence.EntityManager;

import org.jboss.logging.Logger;
import org.keycloak.Config;
import org.keycloak.connections.jpa.JpaConnectionProvider;
import org.keycloak.models.KeycloakSession;
import org.keycloak.models.KeycloakSessionFactory;
import org.keycloak.models.UserProvider;
import org.keycloak.models.UserProviderFactory;
import org.keycloak.models.utils.KeycloakModelUtils;
import org.keycloak.provider.ProviderConfigProperty;
import org.keycloak.provider.ProviderConfigurationBuilder;

/** Selected at build time with --spi-user--provider=namuroh. */
public class NamurohUserProviderFactory implements UserProviderFactory<UserProvider> {

    private static final Logger log = Logger.getLogger(NamurohUserProviderFactory.class);

    private int maxAttempts;
    private Supplier<String> ids;

    @Override
    public String getId() {
        return "namuroh";
    }

    @Override
    public void init(Config.Scope config) {
        maxAttempts = config.getInt("max-attempts", 5);
        String forced = config.get("test-first-ids", "");
        Queue<String> queue = new ConcurrentLinkedQueue<>();
        Arrays.stream(forced.split(",")).map(String::trim).filter(s -> !s.isEmpty()).forEach(queue::add);
        int forcedCount = queue.size();
        ids = () -> {
            String id = queue.poll();
            return id != null ? id : KeycloakModelUtils.generateId();
        };
        log.infof("namuroh user IDs: up to %d attempts per new user; %d forced test IDs",
                maxAttempts, forcedCount);
    }

    @Override
    public void postInit(KeycloakSessionFactory factory) {
    }

    @Override
    public UserProvider create(KeycloakSession session) {
        EntityManager em = session.getProvider(JpaConnectionProvider.class).getEntityManager();
        return new NamurohUserProvider(session, em, ids, maxAttempts);
    }

    @Override
    public void close() {
    }

    @Override
    public List<ProviderConfigProperty> getConfigMetadata() {
        return ProviderConfigurationBuilder.create()
                .property().name("max-attempts").type(ProviderConfigProperty.INTEGER_TYPE)
                .helpText("IDs to draw for a new user before giving up; 0 keeps Keycloak's behavior (no check)")
                .defaultValue(5).add()
                .property().name("test-first-ids").type(ProviderConfigProperty.STRING_TYPE)
                .helpText("Spike only: comma-separated IDs handed out before random ones, to force collisions")
                .add()
                .build();
    }
}
