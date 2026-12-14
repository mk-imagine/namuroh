# infra

Terraform for the `namuroh` tenancy, production (#89). Layout: ADR 0012. It's applied through OCI Resource Manager, as namurim's is: Terraform 1.5.x, signed in through the console, so no API key exists anywhere. State lives in Resource Manager, never in this repository.

## What it builds

| File | What |
|---|---|
| `network.tf` | The compartment `namuroh`, its VCN and public subnet. Open to the internet: TCP 80 and 443 (the reverse proxy, #35) and WireGuard's UDP port. SSH only while `allow_public_ssh` is on, from one address |
| `compute.tf` | The A1 VM (4 OCPUs, 24 GB, Ubuntu 26.04 Minimal), its 50 GB boot volume, IMDSv2 only, and its **reserved public IP**, which DNS (ADR 0014) and the database's allow list (ADR 0001) use. The IP outlives the instance |
| `storage.tf` | The 75 GB data volume for `/data` (Stage 0, #68), protected from deletion; the private backup bucket, Standard tier, with a lifecycle rule deleting backups after `backup_retention_days` (provisional, #49) |
| `database.tf` | Production's database: Always Free, 26ai, TLS without a wallet, the reserved IP alone on its allow list. ADMIN's password comes from a Vault secret by OCID; Terraform never holds the value (ADR 0013). Protected from deletion |
| `vault.tf` | A default vault and a software-protected key. Secrets are made in the console |
| `iam.tf` | Dynamic groups for the VM and the database. The VM reads only the secrets named in `vm_secret_names` and posts metrics in the `namuroh` namespace; the database may inspect, read and create objects in the backup bucket, never delete them (ADR 0009); Object Storage applies the lifecycle rule |
| `alerts.tf` | The topic `namuroh-alerts` with one email subscription per address (ADR 0015), the Events rule for Oracle's four Always Free warnings (ADR 0001), and a $1 budget |

Not here yet: the heartbeat alarms (with the jobs that post them, #90, #94) and VM backups (#69). The VM itself is set up by the scripts in `host/` and `client/` ("The VM's setup", below).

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
9. Set up the VM ("Setting up a new VM", below). It ends with `allow_public_ssh = false` applied again.

**Later changes:** edit the `.tf` files, run `infra/package.sh`, upload the zip to the stack (**Edit**), then plan, read, and apply that plan job. CI runs `infra/package.sh --check` on every PR that touches `infra/`.

## Checked at the first build

`validate` checks the configuration against the provider's schema, not against Oracle's API. The first build (2026-12-14) checked the rest:
- **The database's sizing fields.** The API accepted `compute_model = "ECPU"`, a count of 2 and 1 TB, and created the database with 1 ECPU and 20 GB. The count of 2 then showed as a change on every plan, so the count is now 1. The storage reads back empty and shows no change.
- **The dynamic groups' policies** with identity domains: IAM accepted both, naming `'Default'/'<group>'`.
- **The Events rule** was accepted with its four event types, taken from Oracle's Autonomous Database events page on 2026-12-14. Whether they match Oracle's events shows only when one fires.

## The VM's setup

Terraform builds the VM; these scripts set it up over SSH, once and again after a rebuild (#126). Each is idempotent.

| Script | Runs on | What |
|---|---|---|
| `host/base.sh` | the VM, as root | Upgrades packages, installs `wireguard-tools`, removes services with no job on a cloud VM (rpcbind among them), opens WireGuard's port in the VM's own firewall, and sets sshd to key-only logins, no root, no X11, and post-quantum key exchange only |
| `host/wireguard-server.sh` | the VM, as root | `wg0` at `10.89.0.1/24` on UDP 51820. Prints the server's public key |
| `host/wg-add-peer.sh` | the VM, as root | Adds or replaces one device on `wg0` without dropping the others. `client/wg-new-peer.sh` installs it as `/usr/local/sbin/namuroh-wg-add-peer` |
| `client/wg-new-peer.sh` | an admin's Mac | Makes a device's keys in a throwaway container, registers the device on the VM, and writes its tunnel file |

CI runs shellcheck on them. Not here yet: Docker on the data volume, the firewall rule that keeps containers off the metadata endpoint (ADR 0013), and the deployer (ADR 0011).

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
5. Close public SSH: set `allow_public_ssh = false`, then plan, read and apply. Check `ssh namuroh` again.
6. If `base.sh` printed "reboot required": `ssh namuroh 'sudo systemctl reboot'`.

**Adding a device:** with the tunnel up, `NAMUROH_ENDPOINT=<public_ip>:51820 infra/client/wg-new-peer.sh <name> 10.89.0.<n>`. Used so far: `.1` the VM, `.2` mac.

**Break-glass, when the tunnel is broken:**
1. Sign in to the console. In Resource Manager, stack `namuroh`, **Edit**: set `allow_public_ssh = true` and `ssh_source_cidr` to the Mac's public address `/32`. Plan, read and apply.
2. Run `ssh -o HostName=<public_ip> namuroh`. The VM's own firewall still accepts port 22; only the security list closes it.
3. Fix WireGuard, then set `allow_public_ssh` back to false. Plan, read and apply.

The last resort is the serial console, which needs a local password; none is set.

**Re-running the setup:** `ssh namuroh 'sudo bash -s' < infra/host/<script>.sh`.
