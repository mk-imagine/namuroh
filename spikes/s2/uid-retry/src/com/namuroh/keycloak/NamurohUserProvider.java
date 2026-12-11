package com.namuroh.keycloak;

import java.util.function.Supplier;

import jakarta.persistence.EntityManager;

import org.jboss.logging.Logger;
import org.keycloak.models.KeycloakSession;
import org.keycloak.models.ModelException;
import org.keycloak.models.RealmModel;
import org.keycloak.models.UserModel;
import org.keycloak.models.jpa.JpaUserProvider;
import org.keycloak.models.jpa.entities.UserEntity;

/**
 * Keycloak's own JPA user provider, except that a new user's random ID is
 * checked before the insert, and replaced if another user already has it.
 *
 * <p>The check comes before the insert because a failed insert marks the whole
 * request's transaction for rollback, so nothing can be retried after it. Two
 * sign-ups drawing the same new ID at the same moment would both pass the
 * check; USER_ENTITY's primary key then refuses the second, which fails
 * cleanly, as Keycloak does today.
 */
public class NamurohUserProvider extends JpaUserProvider {

    private static final Logger log = Logger.getLogger(NamurohUserProvider.class);

    private final Supplier<String> ids;
    private final int maxAttempts;

    NamurohUserProvider(KeycloakSession session, EntityManager em, Supplier<String> ids, int maxAttempts) {
        super(session, em);
        this.ids = ids;
        this.maxAttempts = maxAttempts;
    }

    // JpaUserProvider's version draws the ID itself; route it through ours.
    @Override
    public UserModel addUser(RealmModel realm, String username) {
        return addUser(realm, null, username, true, true);
    }

    // An explicit ID (a realm import, say) passes through unchanged.
    @Override
    public UserModel addUser(RealmModel realm, String id, String username,
                             boolean addDefaultRoles, boolean addDefaultRequiredActions) {
        return super.addUser(realm, id != null ? id : unusedId(), username,
                addDefaultRoles, addDefaultRequiredActions);
    }

    private String unusedId() {
        if (maxAttempts == 0) {
            return ids.get(); // spike baseline: Keycloak's own behavior, no check
        }
        for (int attempt = 1; attempt <= maxAttempts; attempt++) {
            String id = ids.get();
            if (em.find(UserEntity.class, id) == null) {
                return id;
            }
            log.warnf("New user ID %s is already taken (attempt %d of %d); drawing another",
                    id, attempt, maxAttempts);
        }
        throw new ModelException("No unused user ID after " + maxAttempts
                + " attempts; is the random number generator broken?");
    }
}
