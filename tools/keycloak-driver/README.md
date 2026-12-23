# keycloak-driver

Keeps Keycloak's Oracle driver files (`ojdbc17`, `orai18n`) in `services/keycloak/Dockerfile` at the version Keycloak names for the release on its `FROM` line: the `oracle-jdbc.version` property in Keycloak's own `pom.xml` at that release's tag (ADR 0016, ADR 0004). Standard library only.

```sh
python3 tools/keycloak-driver/driver.py check  services/keycloak/Dockerfile   # exit 1 on a mismatch
python3 tools/keycloak-driver/driver.py update services/keycloak/Dockerfile   # exit 3 when nothing changed
python3 -m unittest discover -s tools/keycloak-driver -p 'test_*.py'          # offline tests
```

- **`check`** runs in CI's `keycloak` job on every PR that touches Keycloak, so a Keycloak upgrade can't merge with the old driver.
- **`update`** downloads both jars from Maven Central, checks each against the SHA-256 Central publishes beside it, and rewrites both `ADD --checksum` lines (URL and checksum). A jar without a published SHA-256 is refused; Central has them from 23.26.2 on.
- **The workflow** `.github/workflows/keycloak-driver.yml` runs `update` on Dependabot's Keycloak PRs and pushes the result to the PR. It runs on `pull_request_target`, so it keeps ADR 0016's three guards: Dependabot's PRs from this repository only; the Keycloak tag must match a strict version pattern (checked here, before it goes into any URL); and the PR's code is never checked out or run. The workflow's commit doesn't start CI, so the PR's checks need one click to run again.

**Tags:** a release such as `26.8.2`, or quay.io's rebuild of one, such as `26.8.2-4`: the same Keycloak on a newer base image, under a tag that never moves, while the plain tag moves to the newest rebuild. Dependabot proposes rebuilds too (#271). A rebuild's driver version is its release's, so only the release part goes into the `pom.xml` URL.

A deliberate mismatch, such as a driver security fix taken by hand between Keycloak releases, fails `check`; how such a PR gets through is open (ADR 0016).
