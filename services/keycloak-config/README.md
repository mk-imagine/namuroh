# keycloak-config

[keycloak-config-cli](https://github.com/adorsys/keycloak-config-cli), pinned by digest: how a realm file reaches Keycloak, first and every time after (#20, ADR 0004). Keycloak's own import only creates a realm, and skips one that exists, so it isn't used.

It runs as a deploy step once Keycloak is ready (`keycloak-config` in `compose.yaml`, profile `deploy`), signs in to Keycloak's admin API, and makes the realm match its file:

- **It creates the realm** the first time, and **changes it in place** after: clients keep their internal IDs, so sessions and refresh tokens survive a change.
- **It deletes only what it created itself** (its "remote state", kept in realm attributes), and **never users**. A group, client or role the file stops listing, and that it created, is deleted; one added by hand in the console is left alone.
- **Realm settings are authoritative only where the file names them.** A setting left out of the file keeps whatever value Keycloak has, so the file names each one it means to own (`displayName`, for one). A setting the file names and someone changes in the console goes back to the file's value at the next deploy.
- **Every run applies the file, changed or not** (`IMPORT_CACHE_ENABLED: "false"`, #171). keycloak-config-cli's import cache, on by default, skips a file whose checksum matches the last run's, so a console edit to a setting the file names would outlast deploys. Keycloak's test (`services/keycloak/test.sh`) checks that the same file again resets one.
- **Placeholders** are `$(env:NAME)`, from the step's environment. Secrets arrive as files (ADR 0013): the image starts through Keycloak's `file-env.sh` (`services/keycloak/`, the build context `keycloak`), which reads each `<NAME>_FILE` under `/run/secrets/` into `<NAME>` first, `KEYCLOAK_PASSWORD` included. An undefined placeholder is an error.
- **The master realm** has a file too, `master.json`, naming only brute-force protection and `frontendUrl` (#141). Keycloak's owner run sets that `frontendUrl` first, so here it changes nothing (`services/keycloak/README.md`, "The admin console").
- **Production's realm is in the image,** at `/config/` (`services/keycloak/realm/production/`), since production mounts no host folders (#92). The local stack mounts its own realm over it.
- **The image's entrypoint** is the base image's own, copied into the Dockerfile after `file-env.sh`. Keycloak's test runs this image, so a base image that changes its entrypoint shows up there.
- **Its tag names the Keycloak release it was tested against** (`6.6.0-26.8.1` for Keycloak 26.8.x). It should follow `services/keycloak`'s release.

**The admin credential** is the bootstrap admin the owner run creates (ADR 0004). Replacing that account with a permanent one is open in ADR 0004, and this step's credential moves with it.
