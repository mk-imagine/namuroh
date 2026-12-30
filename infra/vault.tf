# Production's secrets (ADR 0013): a default vault with a software-protected
# key. Terraform creates the vault and key, never a secret's value: secrets
# are made in the console, named as in local.vm_secret_names, below.
resource "oci_kms_vault" "namuroh" {
  compartment_id = oci_identity_compartment.namuroh.id
  display_name   = "namuroh-secrets"
  vault_type     = "DEFAULT"
}

resource "oci_kms_key" "secrets" {
  compartment_id      = oci_identity_compartment.namuroh.id
  display_name        = "namuroh-secrets-key"
  management_endpoint = oci_kms_vault.namuroh.management_endpoint
  protection_mode     = "SOFTWARE"

  key_shape {
    algorithm = "AES"
    length    = 32
  }
}

# The Vault secrets the VM's deployer may read (ADR 0013), one policy
# condition each. A local, not a variable: the list belongs to the release
# (every secret its compose file names must be here; check-release.sh checks
# it), so a stack's stored value must never override it (#161).
locals {
  vm_secret_names = [
    "db-admin",
    "db-svc-whoami-owner",
    "db-svc-whoami-runtime",
    "db-svc-keycloak-owner",
    "db-svc-keycloak-runtime",
    "db-svc-pages-owner",
    "db-svc-pages-runtime",
    "db-svc-quakes-owner",
    "db-svc-quakes-runtime",
    "db-svc-lottery-owner",
    "db-svc-lottery-runtime",
    "keycloak-bootstrap-admin",
    "keycloak-client-gateway",
    "redis-gateway",
    # The nightly backup's dump password (ADR 0009), which the migrations
    # store for its job; kept in the password manager too, for restores.
    "db-backup-dump",
    # The keep-alive user's password (ADR 0001): the migrations create the
    # user with it, and the VM's daily keep-alive signs in with it.
    "db-keepalive",
    # The deployer's own: GitHub's read:packages token; never given to a
    # container (ADR 0011, ADR 0013).
    "deployer-registry-token",
  ]
}
