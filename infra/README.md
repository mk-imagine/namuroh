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

Not here yet: the heartbeat alarms (with the jobs that post them, #90, #94), VM backups (#69), and anything on the VM itself.

## The first build

The database needs ADMIN's password from a Vault secret that doesn't exist until the vault does, so the first build takes two applies.

1. Run `infra/package.sh`: `terraform fmt` and `validate` in Docker, then `dist/namuroh-stack.zip`.
2. In the `namuroh` tenancy's Resource Manager, create stack `namuroh` from the zip, and set `ssh_public_key`, `alert_emails` (two addresses) and, while setting up WireGuard, `allow_public_ssh = true` with `ssh_source_cidr` as your current address `/32`.
3. **Plan**, read it, then **Apply** with that plan job. This builds everything but the database.
4. In the vault the apply made (output `vault_id`), create the secret `db-admin` with ADMIN's password, encrypted with `namuroh-secrets-key`. Autonomous Database's rules: 12 to 30 characters, with upper and lower case and a digit, no double quote.
5. Set `admin_password_secret_id` to that secret's OCID, then plan and apply again: the database, its dynamic group and its backup policy.
6. Confirm both subscriptions from their inboxes.
7. **Take over from the console:** once the new topic and budget work, delete the console's old topic, its subscriptions and its budget, so alerts don't arrive twice.
8. Set up WireGuard on the VM over SSH, then set `allow_public_ssh = false` and apply again.

**Later changes:** edit the `.tf` files, run `infra/package.sh`, upload the zip to the stack (**Edit**), then plan, read, and apply that plan job. CI runs `infra/package.sh --check` on every PR that touches `infra/`.

## To verify at the first plan

`validate` checks the configuration against the provider's schema, not against Oracle's API. Watch the first plan and apply for:
- the database's sizing fields (`compute_model`, `compute_count`, `data_storage_size_in_tbs`), which Always Free mostly ignores but the API may still require or refuse;
- the dynamic groups and their policies in a tenancy with identity domains (`'Default'/'<group>'`; `identity_domain` changes the domain's name);
- the Events rule's four event types, taken from Oracle's Autonomous Database events page on 2026-12-14.
