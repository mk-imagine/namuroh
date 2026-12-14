# Production's secrets (ADR 0013): a default vault with a software-protected
# key. Terraform creates the vault and key, never a secret's value: secrets
# are made in the console, named as in var.vm_secret_names.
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
