# ADR 0013: Production's secrets

**Status:** Accepted (2026-12-12), on condition that the spike's cost check finds no charge; it found none (2026-12-14). Proposed the same day. **Revised 2026-12-13** (proposed and accepted the same day): database passwords rotate by runbook, without downtime (#88). **Revised 2026-12-14** (proposed and accepted the same day): how the deployer hands secrets over (#92). **Revised again 2026-12-14** (proposed and accepted the same day): production's Docker is rootful (#92, #126). **Revised once more 2026-12-14** (proposed and accepted the same day): the metadata rule, tested, and its unit, failing closed (#126). **Revised 2026-12-16** (proposed and accepted the same day): the dump password's place and rotation (#57). **Revised again 2026-12-16** (proposed and accepted the same day): the dump password follows Vault's version at each deploy, and a secret's version number can be handed over with it (#169). **Revised 2027-01-01 by ADR 0021** (proposed and accepted the same day): the metadata rule's script writes the egress rules in the same chain (#201).
**Spike:** the secrets spike (#78), results in `spikes/secrets/README.md`; the metadata rule under rootful Docker (#126), results in `spikes/docker-metadata/README.md`.

## Context

Production's VM needs secrets:
- each service's runtime password (ADR 0002);
- for the deploy step only, each schema owner's password and ADMIN's (ADR 0003);
- Keycloak's database password, and the gateway's client secret for Keycloak (ADRs 0004, 0006);
- Redis's password (ADR 0006);
- the nightly backup's dump password, which the migration runner stores, with its Vault version number, in the table the backup job reads (ADR 0009), with a copy of each version in the password manager for restores.

Constraints:
- No production secret ever goes on namurim (ADR 0001).
- Deploys are pulled by the VM (ADR 0011): CI never reaches into it, so CI can't hand it secrets.
- The VM can be lost (the plan's exit criteria): a rebuilt VM must get its secrets back without anyone retyping them.

The plan offered two options: a root-only file on the VM, written by hand over SSH, or OCI Vault, read through the VM's instance principal.

## Decision

**Secrets live in OCI Vault, in the `namuroh` tenancy.**
- A default vault, not a virtual private one, with a software-protected key. Always Free includes both: the spike's cost check found no charge.
- One secret per credential, named for what it unlocks, such as `db-svc-whoami-runtime`, `db-svc-whoami-owner`, `db-admin` and `keycloak-client-gateway`.
- Terraform (#89) creates the vault, the key, the dynamic group and the policy, never a secret's value: Terraform's state would hold any value it sets.
- Values go in through the console. Where only machines need a value, Vault generates it, so no one ever sees it.
  *Note (2026-12-22, #220):* the first service secrets, whoami's and Keycloak's four (2026-12-14), came before this was practiced: they are 30 letters and digits made outside Vault, and stay, since re-creating them isn't needed. From the pages service on (2026-12-17), a service's database passwords are Vault-generated, with the settings in `deploy/README.md`.

**The VM reads secrets through its instance principal.**
- A dynamic group matches production's instance alone.
- A policy names each secret it may read: `Allow dynamic-group … to read secret-bundles in compartment … where target.secret.name = '…'`, one condition per secret.
- No credential for Vault is stored on the VM, in the repository or in CI.

**Only the deployer reads secrets.** Any process on the VM that can reach the metadata endpoint can act as the VM, containers included. So:
- **A firewall rule cuts every container off from the metadata endpoint** (`169.254.169.254`).
- **The deployer runs outside the containers** (#92), reads each secret at deploy time, and hands each service only its own, as files mounted read-only into its container.
- **The deployer checks the rule before starting any service:** if a container can reach the metadata endpoint, it refuses to deploy.

**How a secret reaches a container** (revision 2026-12-14, #92):
- **As a file, never in the container's configuration.** The deployer writes each secret it reads to a root-only in-memory filesystem on the VM, and mounts each file read-only into the container that needs it, at `/run/secrets/<name>`, through Compose's `secrets`. Nothing reaches the VM's disk, and `docker inspect` shows a path, not a value.
- **Each program reads `<NAME>_FILE`:** the path of a file holding what `<NAME>` would. Our own programs read the file themselves: whoami, the gateway, the migration runner, and Redis's start script, which already does. Keycloak and keycloak-config-cli read only environment variables, so our images give each a small start script that reads the file into the variable, then starts the program.
- **The record's compose file says which service gets which secret,** by name, so a new service needs no change on the VM. The deployer never hands over its own secrets, such as the registry token: no container receives them. This adds no reach to the signing key, which could already send a database password to an image it chose (ADR 0011).
- **A secret's version number** (revision 2026-12-16, #169): a service that needs it names `<name>.version` in the record's compose file beside `<name>`. The deployer writes it from the same read as the value, so the two always agree. Only the dump password's uses it.
- **The local stack works the same way:** `tools/stack.sh` writes its generated passwords as files, and `compose.yaml` mounts them, so the tests run secrets as production does.

**Production's Docker is rootful** (revision 2026-12-14, #92, #126):
- **The deployer reads Vault with Oracle's CLI in a container on the host's network,** so nothing beyond Docker is installed on the VM. The firewall rule filters only traffic Docker forwards from its own networks, so that container still reaches the metadata endpoint, and no service container does. Under rootless Docker, every container's traffic leaves the VM as the daemon's user, which the rule must block, so the CLI would have to be installed on the VM itself.
- **Caddy sees each client's address with no tuning,** which its per-client rate limits need (ADR 0017). Rootless Docker passes it on only with RootlessKit 3.0 or later and Docker's userland proxy turned off: a change from this year, whose regressions were still being fixed in 3.3 and 3.4. Rootless Docker also needs a kernel setting, or a capability, to bind ports 80 and 443.
- **The deployer runs as root anyway,** to reach Vault, so a rootless daemon would protect little the deployer doesn't already hold.
- **The rule goes in `DOCKER-USER`:** traffic from Docker's networks to `169.254.169.254` is dropped. Docker's documentation names `DOCKER-USER` as the chain for an administrator's own rules on container traffic, with the iptables backend, Docker's default. Its nftables backend, experimental since Docker 29, has no such chain, so production stays on iptables. **Tested on production's VM** (revision 2026-12-14, #126; see Evidence):
  - **The rules:** port 53 to `169.254.169.254` is let through first, then everything to `169.254.0.0/16` is refused. The port-53 exception keeps DNS working: a container on Docker's default bridge asks the VCN's resolver at that address directly. Containers on Compose's networks ask Docker's own resolver, which works either way.
  - **A unit, `namuroh-metadata-block.service`, puts them in place before Docker starts:** after netfilter-persistent's restore, which replaces the whole filter table, it creates `DOCKER-USER`, its rules and `FORWARD`'s jump to it. Docker keeps all three, adding none twice. A unit run after Docker left about a second at each boot when a restarted container could reach the endpoint.
  - **It fails closed, and rebuilds the chain each time** (decided 2026-12-14).
    - **Failing closed:** Docker requires the unit (`RequiredBy=`), so if the rule can't be put in place, Docker stays down, and the site with it, rather than run with every secret in reach.
    - **Rebuilding:** `DOCKER-USER` is ours alone, so each run flushes it and adds its rules again, the three here and the egress rules of ADR 0021 (revision 2027-01-01, #201), and a partly broken chain comes back whole.
    - **Not yet run on the VM:** both differ slightly from the spike's tested form. #126's setup script checks the result there.
- **A container on the host's network bypasses the rule,** so the allowlist refuses `network_mode: host` for every service (ADR 0011). Only the deployer's Vault reader uses it.

**Rotation is a new secret version.** The deployer reads the current version at each deploy, and a restart picks up a new one. The previous version stays available, and can be promoted back to undo a rotation. The dump password follows the same rule one step removed: the backup job reads its own table, not Vault, and at each deploy the migration runner stores Vault's current version there, with its number, when the number differs from the newest row's (ADR 0009, #169). So promoting the previous version back, then a deploy, undoes a rotation; a rollback, which runs no migrations, doesn't. Each dump names its version, so a restore reads exactly that one (`deploy/README.md`, "Rotating the dump password").

**Database passwords rotate by runbook, not by expiry** (revision 2026-12-13). Service users' passwords never expire (ADR 0002), so nothing forces a rotation; the runbook is what does. Each service user's password rotates on a schedule and at once whenever it may have leaked. Their profiles keep the old password working for a day after a change (ADR 0002), so a rotation has no downtime:
1. Add the new value as a pending version of the secret.
2. `ALTER USER ... IDENTIFIED BY` the new value. The old one still works.
3. Promote the pending version, then redeploy the service, which reads the new one.
4. A day later the old password stops working on its own.

To undo a rotation within the day, promote the previous version back and redeploy.

**After a leak, the old password must stop at once.** Oracle can't know a password leaked; the runbook is how it learns. After step 3:
1. End the rollover: `ALTER USER ... EXPIRE PASSWORD ROLLOVER PERIOD`. The leaked password stops working for new sign-ins.
2. End the user's open sessions, since a changed password doesn't end sessions already signed in: find them in `v$session` and `ALTER SYSTEM KILL SESSION` each one. The service's pool reconnects with the new password.

## Evidence

The secrets spike, 2026-12-12 UTC, in the `qweezy` tenancy with dummy secrets, read from namurim:

| Check | Result |
|---|---|
| Read through the instance principal, from a container | The value came back on the first try, in about 1.9 s for the whole container run, with no credential on the VM |
| Before any policy existed | Refused: `NotAuthorizedOrNotFound` (404) |
| A policy naming one secret | The other secret in the same vault was refused: `NotAuthorizedOrNotFound` (404) |
| Containers by default | The CLI container got the VM's identity from the metadata endpoint, with nothing else |
| A firewall rule on the containers' traffic | Blocked their reads; another user on the same VM still reached the endpoint |
| Rotation | A new version was current at once and read next; the old one stayed, as "previous", and could be promoted back |
| Removing the policy and dynamic group | The next read was refused |
| Cost | No charge: qweezy's costs for 2026-12-11 to 2026-12-13 show $0.00 for every service, and no line at all for Vault, Key Management or Secrets (read 2026-12-14 UTC) |
| Deletion | The secrets were scheduled 1 day out and the key and vault 7 days out, the shortest periods allowed: gone on 2026-12-15 and 2026-12-21 |

**The metadata rule under rootful Docker** (revision 2026-12-14, #126), the spike in `spikes/docker-metadata/README.md`. It ran on production's VM, 2026-12-14 UTC: Ubuntu 26.04.1 LTS, kernel 7.0.0-1017-oracle, iptables v1.8.11 (nf_tables), Docker 29.10.2 with its iptables firewall backend.

| Check | Result |
|---|---|
| Containers before the rule | On the default bridge and a user-defined network, each reached the endpoint; one read the instance's OCID |
| The rule in `DOCKER-USER` | Both networks cut off: "Connection refused" |
| DNS through the VCN resolver | Worked from both networks. Without the port-53 exception, the default bridge's failed: its `resolv.conf` names the VCN resolver itself. A user-defined network's worked anyway, through Docker's embedded resolver |
| Ordinary internet | Worked from the user-defined network (`ghcr.io:443`) |
| The host, and a container on the host's network | Both still reached the endpoint; the host read it (200) |
| `systemctl restart docker` | The rules survived on their own, once each, still first |
| A reboot, with a unit ordered after Docker | The rules came back, but Docker restarted a probe container about 1 s before the unit ran, and the probe reached the endpoint 5 times |
| A reboot, with a unit ordered after netfilter-persistent and before Docker | The unit made `DOCKER-USER`, its rules and `FORWARD`'s jump 3.75 s before the probe restarted, and the probe never reached the endpoint. Docker kept all three, with none twice. The same across a Docker restart |
| Tidying up | `iptables-save` differed from the baseline only by Docker's own rules |

## Consequences

- **The deployer holds every secret's key.** Taking over the deployer means reading every secret the VM may read, so it stays small and does nothing else.
- **A missing firewall rule would expose every secret to every container.** The deployer's check turns that into a failed deploy rather than a silent gap.
- **Services start only when Vault answers.** Secrets are read at deploy time, so running services aren't affected if Vault is briefly down; a deploy then fails and can be retried.
- **A lost VM costs no secrets.** A rebuilt VM matching the dynamic group reads them again; if its instance ID changes, the dynamic group's rule changes with it, in Terraform.
- **Deleting a vault takes at least 7 days** and can be canceled until then, so a mistaken deletion is recoverable. A secret's deletion also waits at least a day.
- **People who can read secret bundles can view values in the console.** Only the tenancy's administrators get that right.
- **Always Free allows 150 secrets and 40 versions of each,** far more than production needs.
- **A container that escapes Docker is root on the VM** (revision 2026-12-14: rootful). What stands in the way is Docker's defaults (namespaces, seccomp, dropped capabilities) and the deployer's allowlist, which refuses privileged containers, host folders, the host's network and added capabilities (ADR 0011).
- **Production's Docker differs from namurim's,** which is rootless. The release scripts already run under both; the deployer's tests run under namurim's.

## Alternatives considered

- **A root-only file, written by hand over SSH.** No cloud dependency, but every password passes through a person, rotation has no history or rollback, and a rebuilt VM needs every secret typed in again.
- **Each service reads its own secrets.** Each language would carry Oracle's SDK, and every container would need the metadata endpoint, so any container could read every secret the VM may.
- **A virtual private vault.** An isolated HSM partition, billed; Always Free doesn't include it.
- **Rootless Docker in production** (revision 2026-12-14). The daemon wouldn't run as root, and the firewall rule on its user is the one tested on namurim. But the deployer would need Oracle's CLI installed on the VM to reach Vault, client addresses need RootlessKit 3.0 or later with the userland proxy off, and ports 80 and 443 need a kernel setting or a capability.
- **Environment variables** for handing secrets over (revision 2026-12-14). Every program reads them, but they'd sit in each container's configuration, visible to `docker inspect`, and pass to every child process.
- **Secrets from CI.** Deploys are pulled (ADR 0011), so CI has no way to deliver them, and GitHub would hold production's passwords.

## Open for Phase 1

- **How the deployer hands secrets over** (#92). *Decided (revision 2026-12-14):* see How a secret reaches a container.
- **Production's Docker mode,** rootful or rootless, and its firewall rule. On namurim's rootless Docker, a rule on the containers' user worked; with rootful Docker it would go in `DOCKER-USER` (not tested). *Decided (revision 2026-12-14):* rootful, with the rule in `DOCKER-USER`; see Production's Docker is rootful. *Tested (revision 2026-12-14):* the spike in `spikes/docker-metadata/`.
- **If the rule's unit fails at boot** (revision 2026-12-14, #126): whether Docker starts anyway (`WantedBy=`, as tested) or stays down until it's fixed (`RequiredBy=`, failing closed; untested). Started anyway, every container could reach the endpoint, and the deployer's check would refuse deploys, but running services would keep running. *Decided (2026-12-14):* Docker stays down; see The rule goes in `DOCKER-USER`.
- **Runbooks:** rotating a database password (the steps above, tried once on namuroh-dev) and the gateway's client secret; and what to do if a secret leaks.
- **How often database passwords rotate,** and what reminds us: for example yearly, through the alert channel (ADR 0015).
- **Detecting a leak.** The database accepts connections only from its allow list (ADR 0001), so a leaked password is useful only from the VM, where the deployer's secrets are already within reach. The likelier leaks are a password pasted where it shouldn't be (a log, a PR, a chat) and a compromised VM. GitHub's secret scanning catches some of the first. Beyond that, auditing sign-ins and alerting on unusual ones (an unexpected user, client or time) is not designed yet.
- **Vault's automatic rotation** for some target systems, seen in the console, not tried.
