# Spike: how production's secrets reach the VM (#78)

**Status:** Run 2026-12-11 (2026-12-12 UTC). Questions 1–4 and 6 pass. The vault, the key and the secrets are scheduled for deletion (7); confirm on or after 2026-12-21 that they're gone.
**Issue:** #78. Its answer shapes the deployer (#92) and Terraform (#89).

## The question

Production needs secrets: each service's runtime password, the migration runner's owner passwords and ADMIN's, Keycloak's client secrets, and the dump password. None of them may ever go on namurim (ADR 0001). The plan's two options:

- **A root-only file on the VM.** Releases are pulled (ADR 0011), so CI never reaches the VM, and the file would be written and kept up to date by hand over SSH.
- **OCI Vault,** read through the VM's instance principal: no credential is stored on the VM, and a rotation is a new secret version in Vault, not an edit on the VM.

What Oracle's docs say (read 2026-12-11):
- Always Free includes every software-protected master encryption key, 150 secrets per tenancy, and 40 versions of each secret. Virtual private vaults aren't included.
- Secrets have moved from Vault into a separate Secret Management service.
- A deleted secret waits at least a day before it's gone.
- A secret bundle holds at most 25 KB.
- **Not stated:** the price of a default (shared) vault itself; whether reading a secret is billed or rate-limited; how long a vault or key waits before deletion; the policy that lets an instance read a secret's content. Oracle's price list refused automated reading (HTTP 403).

What the Vault option assumes, and this spike checks:

1. **It costs nothing:** a default vault, a software-protected key and a few secrets show $0 in the tenancy's Cost Analysis, a day or more later.
2. **The VM reads a secret through its instance principal,** from inside a container, with no config file or key on disk.
3. **Access can be limited to named secrets:** a policy that allows one secret refuses another in the same vault.
4. **Containers and the instance principal:** by default, can every container on the VM reach the metadata endpoint, and so read every secret the VM may read? Can a firewall rule stop that for all but one container? The answer decides whether each service reads its own secrets, or the deployer alone reads them and hands each service only its own.
5. **Getting a secret in** without its content landing in Terraform's state, shell history or logs: through the console, or the CLI reading the content from a file or stdin.
6. **Rotation:** a new secret version is what the next read returns, and the old version can be retired.
7. **Deletion:** how long a secret, a key and a vault wait before they're deleted, whether that can be canceled, and whether anything pending deletion still counts or costs.

## Pass

Questions 1, 2 and 3 answered yes: then Vault is the choice. If 1 fails (a cost) or 2 fails, the root-only file is. Question 4 decides the design either way. 5, 6 and 7 are recorded, for the runbooks and for the cleanup.

## Where it runs

In the `qweezy` tenancy, because the `namuroh` tenancy has no VM yet. The test VM is namurim, the only VM there.
- **Only dummy secrets,** with made-up values. No production credential ever goes on namurim.
- **namurim's access is temporary:** the dynamic group and policy are deleted at the end.
- The vault goes in the `namuroh-dev` compartment.

## Steps

1. **In the console** (sign-in through KeePassXC; two prompts):
   - a default vault, `spike-secrets`, with a software-protected AES key;
   - two secrets with dummy content, `spike-a` and `spike-b`;
   - a dynamic group, `spike-secrets-namurim`, whose rule matches namurim's instance OCID alone;
   - a policy allowing that group to read `spike-a`'s content only, for example `Allow dynamic-group 'Default'/'spike-secrets-namurim' to read secret-bundles in compartment namuroh-dev where target.secret.name = 'spike-a'`. The exact form is part of question 3.
2. **On namurim,** through its tmux pane, in Oracle's OCI CLI container, pinned by digest, with `--auth instance_principal`:
   - read `spike-a`'s content, and compare it with the dummy value (question 2);
   - read `spike-b`: expect a refusal (question 3).
3. **The metadata endpoint from a container** (question 4): whether a plain container can reach `169.254.169.254`. If it can, try a `DOCKER-USER` firewall rule that blocks it for all containers but one network, then remove the rule and confirm namurim's firewall is as before.
4. **Rotation** (question 6): add a version to `spike-a` from a file in the console or the CLI, read again, then retire the old version.
5. **Cost** (question 1): check qweezy's Cost Analysis for Vault after at least a day.
6. **Cleanup** (question 7): schedule the secrets, the key and the vault for deletion, at the shortest period allowed; delete the dynamic group and the policy; remove the CLI image from namurim. Record the deletion dates, and confirm later that they happened.

## Results

Run 2026-12-12 UTC, in `qweezy`: a default vault `spike-secrets` and a software-protected AES-256 key `spike-secrets-key`, both in `namuroh-dev`; two secrets with made-up values; a dynamic group matching namurim's instance alone. On namurim, Oracle's OCI CLI image (`ghcr.io/oracle/oci-cli@sha256:4e34755e9e7515190a359b1e2ed227748d762428588aa4a52dbb7dc816f4c0e6`) ran under namurim's rootless Docker, as the `agent` user.

| Question | Result |
|---|---|
| 1. It costs nothing | **Passes.** qweezy's costs for 2026-12-11 to 2026-12-13 by service, read 2026-12-14 UTC through the Usage API (the data Cost Analysis shows): every service $0.00, and Vault, Key Management and Secrets have no line at all |
| 2. Read through the instance principal, from a container | **Passes.** `spike-a`'s value came back on the first try after the policy was created, in about 1.9 s for the whole container run. No config file or key on namurim. Before the policy existed, the same read was refused: `NotAuthorizedOrNotFound` (404) |
| 3. Access limited to named secrets | **Passes.** With `Allow dynamic-group 'Default'/'spike-secrets-namurim' to read secret-bundles in compartment namuroh-dev where target.secret.name = 'spike-a'`, `spike-b` in the same vault was refused: `NotAuthorizedOrNotFound` (404) |
| 4. Containers and the instance principal | **Every container gets it by default:** the CLI container read the secret with nothing but the metadata endpoint. **A firewall rule takes it away:** `iptables -I OUTPUT 1 -d 169.254.169.254/32 -m owner --uid-owner <agent> -j REJECT` made the container's read fail (connection to the metadata endpoint timed out), while the `ubuntu` user on the same VM still reached the endpoint (200). Removed afterward; namurim's `OUTPUT` rules matched their saved copy |
| 5. Getting a secret in | **The console works,** typed into the form. The console can also **generate** a secret's value, so nobody sees it, and offers **automatic rotation** for some target systems. Not tried: the CLI, or Terraform, whose state would hold any content it sets |
| 6. Rotation | **Passes.** A new version became current at once, and the next read returned it. The old version becomes "previous": it can be promoted back to current (a rollback), but can't be deleted until a later version pushes it out. A version can also be created as **pending**, stored without becoming current |
| 7. Deletion | A secret's deletion date defaults to 30 days out (the docs: at least a day). A vault can be scheduled no sooner than 7 days out, and canceled until then; its form also defaults to about 30 days. The dynamic group and the policy deleted at once, and namurim's next read was refused. Scheduled 2026-12-14 UTC: the secrets 1 day out and the key and vault 7 days out were accepted |

### Findings

1. **Vault works for production's secrets, with no credential on the VM.** The VM reads them through its instance principal, and a policy can name each secret.
2. **Every container on the VM can act as the VM.** The metadata endpoint hands the instance principal to any process that can reach it. So either each service's policy names only its own secrets and every service may read the VM's whole list, or containers are cut off from the endpoint and one reader hands each service its own. On namurim, rootless Docker sends all containers' traffic as one user, so a rule on that user cuts off every container at once; a reader running as another user keeps access. Production's Docker setup isn't decided; with rootful Docker the rule would go in `DOCKER-USER` instead (not tested).
3. **Rotation has a built-in rollback,** through the previous version, and staging, through pending versions.
4. **Vault can generate a value no one sees,** which suits passwords only the database and the service need.

### Cleanup

- Done 2026-12-12: the policy `spike-secrets-namurim` and the dynamic group `spike-secrets-namurim` deleted, and namurim refused afterward; the CLI image and the temporary files removed from namurim.
- Scheduled 2026-12-14 03:59 UTC, at the shortest periods allowed, after the cost check: the secrets `spike-a` and `spike-b` are deleted on 2026-12-15 03:59 UTC, and the key `spike-secrets-key` and the vault `spike-secrets` on 2026-12-21 03:59 UTC.
- Still to do: on or after 2026-12-21, confirm in the console that all four are gone.
