output "public_ip" {
  description = "The reserved IP: DNS's A records (ADR 0014) and the database's allow list."
  value       = oci_core_public_ip.namuroh.ip_address
}

output "instance_id" {
  value = oci_core_instance.namuroh.id
}

output "image" {
  value = data.oci_core_images.ubuntu.images[0].display_name
}

output "data_volume_id" {
  value = oci_core_volume.data.id
}

output "vault_id" {
  description = "Where to make the secrets named in vm_secret_names, ADMIN's password first."
  value       = oci_kms_vault.namuroh.id
}

output "secrets_key_id" {
  value = oci_kms_key.secrets.id
}

output "database_id" {
  value = length(oci_database_autonomous_database.namuroh) == 0 ? "not created yet: set admin_password_secret_id" : oci_database_autonomous_database.namuroh[0].id
}

output "backup_bucket_uri" {
  description = "The backup bucket's address, as the backup job uploads to it: the settings file's BACKUP_BUCKET_URI (ADR 0009)."
  value       = "https://objectstorage.${var.region}.oraclecloud.com/n/${data.oci_objectstorage_namespace.ns.namespace}/b/${oci_objectstorage_bucket.backups.name}/o/"
}

output "backup_bucket" {
  value = "${data.oci_objectstorage_namespace.ns.namespace}/${oci_objectstorage_bucket.backups.name}"
}

output "alerts_topic_id" {
  value = oci_ons_notification_topic.alerts.id
}

output "public_ssh_open" {
  value = var.allow_public_ssh ? "yes, from ${var.ssh_source_cidr}" : "no"
}

output "compartment_id" {
  description = "The namuroh compartment: the deployer posts its heartbeat here (ADR 0015), as COMPARTMENT_ID."
  value       = oci_identity_compartment.namuroh.id
}

output "drill_compartment_id" {
  description = "The restore drill's compartment (ADR 0009): install-deployer.sh's DRILL_COMPARTMENT_ID."
  value       = oci_identity_compartment.drill.id
}
