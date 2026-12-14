# Production's database (ADR 0001): Always Free, 26ai, TLS without a wallet,
# reachable only from the VM's reserved IP. namurim is on no production allow
# list. Created on the second apply, once ADMIN's password is in a Vault
# secret (admin_password_secret_id): Terraform holds the secret's OCID, never
# its value (ADR 0013).
resource "oci_database_autonomous_database" "namuroh" {
  count = var.admin_password_secret_id == "" ? 0 : 1

  compartment_id = oci_identity_compartment.namuroh.id
  db_name        = "namuroh"
  display_name   = "namuroh"
  db_version     = "26ai"
  db_workload    = "OLTP"
  is_free_tier   = true
  # Required by the API with a compute model; Always Free fixes the real size.
  # It reports 1 ECPU, so the count says 1: a 2 accepted at creation showed as
  # a change on every later plan (first build, 2026-12-14).
  compute_model            = "ECPU"
  compute_count            = 1
  data_storage_size_in_tbs = 1 # ignored for Always Free (20 GB)
  is_auto_scaling_enabled  = false

  secret_id = var.admin_password_secret_id

  is_mtls_connection_required = false
  whitelisted_ips             = [oci_core_public_ip.namuroh.ip_address]

  lifecycle {
    # Production's data. Backups are ours (ADR 0009); Always Free can't restore.
    prevent_destroy = true
  }
}
