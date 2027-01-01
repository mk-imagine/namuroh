# infra

Terraform for the `namuroh` tenancy, production (#89). Layout: ADR 0012. It's applied through OCI Resource Manager, as namurim's is: Terraform 1.5.x, signed in through the console, so no API key exists anywhere. State lives in Resource Manager, never in this repository.

## What it builds

| File | What |
|---|---|
| `network.tf` | The compartment `namuroh`, its VCN and public subnet. Open to the internet: TCP 80 and 443 (the reverse proxy, #35) and WireGuard's UDP port. SSH only while `allow_public_ssh` is on, from one address |
| `compute.tf` | The A1 VM (4 OCPUs, 24 GB, Ubuntu 26.04 Minimal), its 50 GB boot volume, IMDSv2 only, and its **reserved public IP**, which DNS (ADR 0014) and the database's allow list (ADR 0001) use. The IP outlives the instance |
| `storage.tf` | The 75 GB data volume for `/data` (Stage 0, #68), protected from deletion; the private backup bucket, Standard tier, in two tiers: `nightly/` kept `backup_nightly_days` (30) and `monthly/` kept `backup_monthly_days` (365), each with its own lifecycle rule (ADR 0009, #49); and `pre-upgrade/`, the backup of Keycloak's schema before each upgrade, kept `backup_pre_upgrade_days` (90) (ADR 0004, #206) |
| `database.tf` | Production's database: Always Free, 26ai, TLS without a wallet, the reserved IP alone on its allow list. ADMIN's password comes from a Vault secret by OCID; Terraform never holds the value (ADR 0013). Protected from deletion |
| `vault.tf` | A default vault and a software-protected key. Secrets are made in the console |
| `iam.tf` | Dynamic groups for the VM and the database. The VM reads only the secrets named in `vm_secret_names` and posts metrics in the `namuroh` namespace; the database may inspect, read and create objects in the backup bucket, never delete them (ADR 0009); Object Storage applies the lifecycle rule |
| `alerts.tf` | The topic `namuroh-alerts` with one email subscription per address (ADR 0015), the Events rule for Oracle's four Always Free warnings (ADR 0001), a $1 budget, the alarms on the VM's heartbeats (Keycloak's memory among them: `deploy/README.md`, "Keycloak's memory", #24; Keycloak down, within about 15 minutes: "Keycloak down", #175; quake watch's data stale, failing validation or silent: "Quake watch's data", ADR 0021; the lottery's jackpots stale, their job stopped, or silent: "The current jackpots", ADR 0025; and a certificate close to expiry, or none reported: "The certificates", ADR 0014), and three on Oracle's own database metrics: more than 24 of the 30 sessions (ADR 0010, #64), that count gone silent, and over 16 GB of the 20 used |

No VM backups (decided 2026-12-16, #69): a lost VM is rebuilt ("Rebuilding the VM", below), and data-volume backups are a possible future feature (#180). The VM itself is set up by the scripts in `host/` and `client/` ("The VM's setup", below).

## The first build

The database needs ADMIN's password from a Vault secret that doesn't exist until the vault does, so the first build takes two applies.

1. Run `infra/package.sh`: `terraform fmt` and `validate` in Docker, then `dist/namuroh-stack.zip`.
2. In the `namuroh` tenancy's Resource Manager, create stack `namuroh` from the zip, and set `ssh_public_key`, `alert_emails` (two addresses) and, while setting up WireGuard, `allow_public_ssh = true` with `ssh_source_cidr` as your current address `/32`.
3. **Plan**, and read it.
4. **Take over from the console:** delete any topic `namuroh-alerts` made in the console, with its subscriptions, and any budget on the tenancy. Terraform creates both, and the apply fails while they exist: a topic's name must be unique across the tenancy, and a compartment can't have a second budget. A deleted topic takes a few minutes to go. Until step 8, nothing reaches the topic.
5. **Apply** with the plan job from step 3. This builds everything but the database.
6. In the vault the apply made (output `vault_id`), create the secret `db-admin` with ADMIN's password, encrypted with `namuroh-secrets-key`. Autonomous Database's rules: 12 to 30 characters, with upper and lower case and a digit, no double quote.
7. Set `admin_password_secret_id` to that secret's OCID, then plan and apply again: the database, its dynamic group and its backup policy.
8. Confirm both subscriptions from their inboxes.
9. Set up the VM ("Setting up a new VM", below). It ends with `allow_public_ssh = false` applied again, and `ssh_source_cidr` deleted from the stack's variables.

**Later changes:** edit the `.tf` files, run `infra/package.sh`, upload the zip to the stack (**Edit**), then plan, read, and apply that plan job. CI runs `infra/package.sh --check` on every PR that touches `infra/`. The secrets the VM may read are `local.vm_secret_names` in `vault.tf`, not a stack variable, so a change there reaches the policy with the upload alone (#161).

## Checked at the first build

`validate` checks the configuration against the provider's schema, not against Oracle's API. The first build (2026-12-14) checked the rest:
- **The database's sizing fields.** The API accepted `compute_model = "ECPU"`, a count of 2 and 1 TB, and created the database with 1 ECPU and 20 GB. The count of 2 then showed as a change on every plan, so the count is now 1. The storage reads back empty and shows no change.
- **The dynamic groups' policies** with identity domains: IAM accepted both, naming `'Default'/'<group>'`.
- **The Events rule** was accepted with its four event types, taken from Oracle's Autonomous Database events page on 2026-12-14. Whether they match Oracle's events shows only when one fires.

Not yet checked: **the database's metrics** (#64). The alarms on sessions and storage read Oracle's `Sessions` and `StorageUsed` (namespace `oci_autonomous_database`), filtered by `resourceId`. Oracle's metrics page doesn't say whether an Always Free database emits them. After the apply, in Metrics Explorer: both have points for production's database, under that dimension's name; `Sessions` matches ADMIN's `select type, count(*) from v$session group by type` closely enough to tell whether it counts Oracle's own sessions, as the 30 does; and `StorageUsed` is in GB. If `Sessions` never arrives, its absence alarm fires an hour after the apply.

Not yet checked: **an absence alarm on a metric never posted.** Oracle's documentation describes `absent()` for a stream that posted and went quiet; whether it fires for one that never posted, it doesn't say, and the alerts spike tested only the first. So `quakes_silent` may stay OK from the apply until quake watch first posts `quakes_age_hours`, and won't catch a first deploy whose service never answers. After that deploy, in Metrics Explorer: `quakes_age_hours` and `quakes_invalid_runs` (namespace `namuroh`) have points with `source = backup-check`. What `quakes_silent` does meanwhile answers the question for `Sessions` too. The same goes for `certificate_silent` and `certificate_left_ratio` (ADR 0014), and for `lottery_silent` with `lottery_age_hours` and `lottery_stopped` (ADR 0025): their points come before the lottery's switch is first on.

## The VM's setup

Terraform builds the VM; these scripts set it up over SSH, once and again after a rebuild (#126). Each is idempotent.

| Script | Runs on | What |
|---|---|---|
| `host/base.sh` | the VM, as root | Upgrades packages, installs `wireguard-tools`, removes services with no job on a cloud VM (rpcbind among them), opens WireGuard's port in the VM's own firewall, and sets sshd to key-only logins, no root, no X11, and post-quantum key exchange only |
| `host/wireguard-server.sh` | the VM, as root | `wg0` at `10.89.0.1/24` on UDP 51820. Prints the server's public key |
| `host/wg-add-peer.sh` | the VM, as root | Adds or replaces one device on `wg0` without dropping the others. `client/wg-new-peer.sh` installs it as `/usr/local/sbin/namuroh-wg-add-peer` |
| `client/wg-new-peer.sh` | an admin's Mac | Makes a device's keys in a throwaway container, registers the device on the VM, and writes its tunnel file |
| `host/data-volume.sh` | the VM, as root | Formats the data volume only when it's the one blank disk, and refuses otherwise. Mounts it at `/data` by UUID, `nofail` |
| `host/metadata-block.sh` | the VM, as root | `namuroh-metadata-block.service`: before Docker starts, it writes `DOCKER-USER` whole: three rules that keep every container off `169.254.0.0/16`, DNS aside (ADR 0013), and seven that say what containers may reach outside the VM (ADR 0021; `deploy/README.md`, "The egress rules"). `--metadata-only` writes the first three alone, and `--print` prints them, changing nothing. Docker requires it, so if it fails, Docker doesn't start. A re-run repairs the chain without restarting Docker. Checks the chain, and from a container when Docker runs. Its test, in containers alone: `host/metadata-block-test.sh` |
| `host/docker.sh` | the VM, as root | Rootful Docker 29 from Docker's apt repository, with Compose. Its data and containerd's on `/data`, the iptables firewall backend, rotated logs |
| `host/install-deployer.sh` | the VM, as root | The deployer and its release tools in `/opt/namuroh`, `cosign.pub` and its two settings files in `/etc/namuroh`, the drill's times in `/data/namuroh-deployer` (refusing without `/data` mounted), and its timer, started |
| `client/send-deployer.sh` | an admin's Mac | Sends the deployer's files from a clean checkout and runs `host/install-deployer.sh` with the settings given |

CI runs shellcheck on them, and `metadata-block-test.sh`.

### Docker and the deployer

After WireGuard ("Setting up a new VM", below), over the tunnel, in this order. The firewall spike came first (#126, `spikes/docker-metadata`, 2026-12-14). The rule's unit builds on the form it tested, with two changes: `RequiredBy=docker.service` in place of `WantedBy=`, so Docker fails closed; and the chain written whole on each run, made if missing, emptied, then its rules, in place of a check on the REJECT rule alone. `iptables-restore` does that in one step, so the chain is never empty, even when the rules are applied again while Docker runs. `metadata-block.sh`'s own check, and its first run on the VM, confirm them.

1. **The data volume:**
   ```sh
   ssh namuroh 'sudo bash -s' < infra/host/data-volume.sh
   ```
   A volume it formatted before carries the label `namuroh-data`, so after a rebuild it's mounted again, never formatted.
2. **The rules for containers,** the metadata endpoint's and the egress rules, before Docker, so Docker never starts without them, not even on a rebuilt VM whose volume holds containers:
   ```sh
   ssh namuroh 'sudo bash -s' < infra/host/metadata-block.sh
   ```
3. **Docker:**
   ```sh
   ssh namuroh 'sudo bash -s' < infra/host/docker.sh
   ```
   Where Docker runs already (the spike installed it), its data moves to `/data`, starting empty. It names the folders left behind; remove them by hand: `ssh namuroh 'sudo rm -rf /var/lib/docker /var/lib/containerd'`. Then run `metadata-block.sh` again: it checks the rules from a container.
4. **The deployer.** First: Vault holds every secret in `vm_secret_names` (`deploy/README.md` says who gets each), the database exists, and DNS names the reserved IP (ADR 0014). Then, from a clean checkout of `main`:
   ```sh
   VAULT_ID=<vault_id> OCI_REGION=us-sanjose-1 COMPARTMENT_ID=<compartment_id> REGISTRY_USER=<account> \
     DB_DSN='<descriptor>' BACKUP_BUCKET_URI=<backup_bucket_uri> \
     DRILL_COMPARTMENT_ID=<drill_compartment_id> PUBLIC_IP=<public_ip> infra/client/send-deployer.sh
   ```
   The timer runs the deployer at once, then every five minutes: `ssh namuroh 'journalctl -u namuroh-deployer -f'`.

**If the rule fails, Docker stays down.** Docker requires `namuroh-metadata-block.service`, so if the unit fails (at boot, or when Docker restarts), Docker doesn't start, and the site stays down until the rule is fixed. To see why:
```sh
ssh namuroh 'systemctl status namuroh-metadata-block docker'
ssh namuroh 'sudo journalctl -u namuroh-metadata-block -n 50'
```
To fix it, run `metadata-block.sh` again: it rewrites the rules file (`/etc/namuroh/docker-user.rules`) and the unit, and starts the unit. Then start Docker. `reset-failed` clears the count of failed starts, which Docker's own unit limits to 3 a minute:
```sh
ssh namuroh 'sudo systemctl reset-failed docker.service && sudo systemctl start docker.service'
```
Never restart or stop the unit while Docker runs: Docker restarts or stops with it. To apply the rules again, run `metadata-block.sh`, or `sudo systemctl reload namuroh-metadata-block`.

**The deployer's settings.** None is a secret. On a re-run, each one left unset keeps the VM's value, so updating the deployer is `infra/client/send-deployer.sh` alone.

| Setting | From |
|---|---|
| `VAULT_ID` | The stack's output `vault_id` |
| `OCI_REGION` | The stack's region, `us-sanjose-1` |
| `COMPARTMENT_ID` | The stack's output `compartment_id`: where the deployer posts its heartbeat (ADR 0015) |
| `BACKUP_BUCKET_URI` | The stack's output `backup_bucket_uri`: where the nightly backup uploads, and what its hourly check lists (ADR 0009) |
| `DRILL_COMPARTMENT_ID` | The stack's output `drill_compartment_id`: where the monthly restore drill creates and deletes its database (ADR 0009) |
| `PUBLIC_IP` | The stack's output `public_ip`: the only address the drill's database admits |
| `REGISTRY_USER` | The GitHub account whose `read:packages` token is Vault's `deployer-registry-token` (ADR 0011) |
| `DB_DSN` | The database's TLS descriptor: in the console, the database's **Database connection**, TLS selected, the `namuroh_tp` string. In single quotes |
| `SITE_HOST`, `AUTH_HOST` | `namuroh.com` and `auth.namuroh.com` unless set |

**Where things live:**
- **`/data`,** the data volume: Docker's data-root `/data/docker` (volumes, containers, their logs), and containerd's root `/data/containerd`. Docker 29's containerd image store keeps images and layers there, which data-root doesn't move. Its fstab entry is `nofail`, so a missing volume doesn't stop the VM from booting; Docker and containerd then don't start, rather than start empty on the boot volume.
- **`/data/namuroh-deployer`,** the deployer's facts about the database, which outlive the VM (#165): the restore drill's last pass (`drill-passed`) and its first install (`drill-installed`). Only `install-deployer.sh` makes it, once `/data` is mounted. With the volume missing, the drill fails at its start and the hourly check posts a drill age of 9999, so an alarm fires either way.
- **`/opt/namuroh`:** the deployer and the release tools, in the repository's layout. **`/etc/namuroh`:** `cosign.pub`, and the root-only `deployer.env` and `settings.env`.
- **`/var/lib/namuroh-deployer`,** the deployer's state, on the boot volume: it records what this VM deployed. A rebuilt VM starts without it, so its first run deploys the newest release whole, secrets included. An install from before #165 kept the drill's times here too; the next `install-deployer.sh` moves them to `/data/namuroh-deployer`.

**Docker's version:** 29, pinned by apt to its major. `base.sh`'s upgrades bring its patch releases. A new major waits for its release notes, then `ssh namuroh 'sudo env DOCKER_MAJOR=30 bash -s' < infra/host/docker.sh`. Logs rotate at 10 MB, five files a container.

## Rebuilding the VM

When the VM is lost or broken past repair. Tried in production on 2026-12-16 (#163): down 1 h 31 min, about 24 min of it hands-on, in the older order of steps 4 and 5. All data lives in Oracle, and what the VM keeps that matters survives it:
- **The reserved IP** (ADR 0014): DNS and the database's allow list stay as they are.
- **The data volume:** Docker's data, including Redis's sessions, so users stay signed in, and Caddy's certificates, so Let's Encrypt isn't asked again. Also the restore drill's last pass, so its age carries on (#165).
- **Vault's secrets:** the VM's dynamic group matches the instance, and the rebuild's apply updates it, so the new VM reads secrets and posts metrics at once.

Lost with the boot volume:
- the SSH host keys;
- WireGuard's server key (the Mac re-pairs);
- the deployer's state:
  - the first run deploys `main`'s release whole;
  - until the next release, there's nothing to roll back to.

Always Free's Arm allowance is used up by the one VM, so a new VM can't be built beside the old one: the site is down until the rebuild's deploy. "The deployer stopped reporting" fires after about an hour, and clears after the deploy.

**The owner must be at hand** for step 6's tunnel import in the WireGuard app. The site is back before it, at the end of step 5.

1. **Before, if the VM still runs:**
   - Copy the deployer's settings to a root-only file on the Mac: `/etc/namuroh/settings.env` and `deployer.env`, none of them secret ("The deployer's settings", above).
   - Check the stack plans "No changes".
   - Check there's room for the VM's shape. In OCI Cloud Shell (the Mac has no OCI CLI, and the VM's policy has no compute permission):
     ```sh
     oci compute compute-capacity-report create --compartment-id "$OCI_TENANCY" --availability-domain <AD> \
       --shape-availabilities '[{"instanceShape":"VM.Standard.A1.Flex","instanceShapeConfig":{"ocpus":4,"memoryInGBs":24}}]'
     ```
     with the stack's `ocpus` and `memory_gbs`. **Don't go on unless it reports `AVAILABLE`.** Out of capacity, the VM can't be recreated, and the site stays down until there's room.
2. **Lose it,** when it isn't already gone: in the console, **Terminate** the instance, with **Permanently delete the attached boot volume** checked. Termination detaches the data volume and unassigns the reserved IP, but deletes neither.
3. **Rebuild:** in Resource Manager, plan from `main`, and read it:
   - **2 to add:** the instance, and the data volume's attachment;
   - **2 to change, in place:** the reserved IP's `private_ip_id`, and the dynamic group's `matching_rule`;
   - **nothing destroyed.** `prevent_destroy` stops the apply if the reserved IP, the data volume, the bucket or the database would be.

   Apply that plan job. If the create fails for capacity, plan and apply again later; nothing else needs undoing.
4. **Reach it over public SSH:**
   1. **The host key:**
      - wait about 2 minutes, for cloud-init to print the keys;
      - read the new host key from the console ("Admin access", "Setting up a new VM", step 1), or in Cloud Shell with `oci compute console-history capture` then `get-content`;
      - `ssh-keygen -R namuroh` removes every old line, then add the new one.
   2. **Open public SSH** ("Setting up a new VM", step 2).
   3. **`base.sh`** over public SSH ("Setting up a new VM", step 3). It may ask for a reboot: that comes in step 6.
5. **Bring the site back,** over public SSH: the "Docker and the deployer" steps 1–4, each `ssh` with `-o HostName=<public_ip>`, and `send-deployer.sh` with `NAMUROH_SSH_HOSTNAME=<public_ip>`.
   - **`data-volume.sh`** must say `found /dev/…, label namuroh-data`. If it would format anything, stop.
   - **`send-deployer.sh` needs every setting,** since the new VM has none. Step 1's copy can't be sourced by a shell, since `DB_DSN` is unquoted. Export it line by line, in a subshell:
     ```sh
     ( while IFS= read -r l; do [ -n "$l" ] && export "${l%%=*}=${l#*=}"; done < <settings-copy>
       NAMUROH_SSH_HOSTNAME=<public_ip> infra/client/send-deployer.sh )
     ```
   - **Containers left on the volume** start with Docker. The old proxy may answer with errors, and the rest fail for want of secrets, until the deployer's first run, a minute or two after the install, deploys `main`.
6. **Admin access again:**
   - **`wireguard-server.sh`** over public SSH. It prints only the server's public key: check `systemctl is-active wg-quick@wg0`.
   - **Re-pair the Mac** ("Setting up a new VM", step 4): remove the old `namuroh` tunnel from the app first.
   - **Close public SSH** (step 5), and check `ssh namuroh` over the tunnel.
   - **Reboot** if `base.sh` asked. The deployer's next run repairs what the reboot empties: the secrets in `/run`, and the services.
7. **Check:**
   - the deployer's journal: `running <record>`, migrations "nothing to apply";
   - `/login` answers 303, Keycloak's discovery 200, the admin console 404, `/` 200 (the app) and `/api/whoami/me` 401 (the gateway, signed out);
   - a session from before the loss still works, if there was one;
   - one run each of `namuroh-keepalive` and `namuroh-backup-check` passes, the check's drill age counting from the last pass before the loss, not from the rebuild;
   - every alarm is OK again.

   Write down how long the site was down.

## Admin access

Admins reach the VM over WireGuard only, then SSH to `10.89.0.1` (ADR 0017). Public SSH stays closed. Below, `<public_ip>` is the stack's output `public_ip`.

**On the Mac:**
- The key `~/.ssh/namuroh-oci`, the stack's `ssh_public_key`.
- In `~/.ssh/config`:
  ```
  Host namuroh
    HostName 10.89.0.1
    User ubuntu
    IdentityFile ~/.ssh/namuroh-oci
    IdentitiesOnly yes
    HostKeyAlias namuroh
  ```
- In `~/.ssh/known_hosts`, the VM's ED25519 host key as `namuroh ssh-ed25519 AAAA…`. Take it from the console, never from a first connection: the instance's **OS Management** tab, **Console history**, then a capture's **View details**. cloud-init prints the keys at first boot, between `BEGIN SSH HOST KEY KEYS` and `END SSH HOST KEY KEYS`.
- The WireGuard app's tunnel `namuroh` (peer `mac`, `10.89.0.2`), with On-Demand off.

**Connecting:** WireGuard's Mac app runs one tunnel at a time. Activating `namuroh` turns off namurim's tunnel and its On-Demand. Activate `namuroh` and run `ssh namuroh`. When done, activate `namurim` and turn its On-Demand back on.

**Setting up a new VM** (the first build's step 9, and after a rebuild):
1. Put the VM's host key in `known_hosts`, from the console (above). A rebuilt VM has new keys: replace the old line.
2. Open public SSH: in the stack's variables, set `allow_public_ssh = true` and `ssh_source_cidr` to the Mac's public address `/32`. Plan, read the plan (one change, to the security list), and apply that plan job.
3. Run the host scripts over public SSH. `HostKeyAlias` keeps the host key check.
   ```sh
   ssh -o HostName=<public_ip> namuroh 'sudo bash -s' < infra/host/base.sh
   ssh -o HostName=<public_ip> namuroh 'sudo bash -s' < infra/host/wireguard-server.sh
   ```
   Hold another SSH session open while running `base.sh`, until a fresh login works with its sshd settings.
4. Add the Mac:
   ```sh
   NAMUROH_SSH_HOSTNAME=<public_ip> NAMUROH_ENDPOINT=<public_ip>:51820 infra/client/wg-new-peer.sh mac 10.89.0.2
   ```
   Import the file it names in the WireGuard app (**+**, **Import Tunnel(s) from File…**, and ⌘⇧G to paste the path), activate it, then delete the folder. After a rebuild, remove the old `namuroh` tunnel from the app first: the new VM has a new server key. Check `ssh namuroh`.
5. Close public SSH: set `allow_public_ssh = false`, and delete `ssh_source_cidr` from the stack's variables (Variables tab, Actions, Delete), then plan, read and apply. Check `ssh namuroh` again.
6. If `base.sh` printed "reboot required": `ssh namuroh 'sudo systemctl reboot'`.
7. Docker and the deployer ("Docker and the deployer", above).

**Keycloak's admin console** is on the VM's loopback only, through an SSH tunnel: `ssh -N -L 8081:127.0.0.1:8081 namuroh`, then http://localhost:8081/admin/ (`deploy/README.md`, "Keycloak's admin console").

**Adding a device:** with the tunnel up, `NAMUROH_ENDPOINT=<public_ip>:51820 infra/client/wg-new-peer.sh <name> 10.89.0.<n>`. Used so far: `.1` the VM, `.2` mac.

**Break-glass, when the tunnel is broken:**
1. Sign in to the console. In Resource Manager, stack `namuroh`, **Edit**: set `allow_public_ssh = true` and `ssh_source_cidr` to the Mac's public address `/32`. Plan, read and apply.
2. Run `ssh -o HostName=<public_ip> namuroh`. The VM's own firewall still accepts port 22; only the security list closes it.
3. Fix WireGuard, then set `allow_public_ssh` back to false, and delete `ssh_source_cidr` from the stack's variables. Plan, read and apply.

`ssh_source_cidr` is set only while public SSH is open (#143). A stored address outlives the reason for it, and a later opening would use it without anyone noticing; a value stored in the stack also overrides the code's default, which once hid a change (#162). The code's default, `255.255.255.255/32`, matches no one.

The last resort is the serial console, which needs a local password; none is set.

**Re-running the setup:** `ssh namuroh 'sudo bash -s' < infra/host/<script>.sh`. The deployer, after any change to it: `infra/client/send-deployer.sh`.
