locals {
  compartment = "compartment id ${oci_identity_compartment.namuroh.id}"
  vm_group    = "dynamic-group '${var.identity_domain}'/'${oci_identity_dynamic_group.vm.name}'"
}

# The VM, through its instance principal (ADR 0013).
resource "oci_identity_dynamic_group" "vm" {
  compartment_id = var.tenancy_ocid
  name           = "namuroh-vm"
  description    = "Production's VM alone"
  matching_rule  = "instance.id = '${oci_core_instance.namuroh.id}'"
}

resource "oci_identity_policy" "vm" {
  compartment_id = oci_identity_compartment.namuroh.id
  name           = "namuroh-vm"
  description    = "The VM's deployer reads its named secrets (ADR 0013); its jobs post heartbeats (ADR 0015)"
  statements = [
    "Allow ${local.vm_group} to read secret-bundles in ${local.compartment} where any {${join(", ", [for n in local.vm_secret_names : "target.secret.name = '${n}'"])}}",
    "Allow ${local.vm_group} to use metrics in ${local.compartment} where target.metrics.namespace = 'namuroh'",
    # The backups' outside check lists them, names and times only: inspect
    # can't read a dump (ADR 0009, #50).
    "Allow ${local.vm_group} to inspect objects in ${local.compartment} where target.bucket.name = '${oci_objectstorage_bucket.backups.name}'",
  ]
}

# The database, through its resource principal, writing its backups to the
# bucket: inspect, read and create only, never delete (ADR 0009).
resource "oci_identity_dynamic_group" "db" {
  count          = length(oci_database_autonomous_database.namuroh)
  compartment_id = var.tenancy_ocid
  name           = "namuroh-db"
  description    = "Production's database alone"
  matching_rule  = "resource.id = '${oci_database_autonomous_database.namuroh[0].id}'"
}

resource "oci_identity_policy" "db" {
  count          = length(oci_identity_dynamic_group.db)
  compartment_id = oci_identity_compartment.namuroh.id
  name           = "namuroh-db-backups"
  description    = "The database writes its nightly backups (ADR 0009)"
  statements = [
    "Allow dynamic-group '${var.identity_domain}'/'${oci_identity_dynamic_group.db[0].name}' to {OBJECT_INSPECT, OBJECT_READ, OBJECT_CREATE} in ${local.compartment} where target.bucket.name = '${oci_objectstorage_bucket.backups.name}'",
  ]
}

# Object Storage itself deletes old backups for the bucket's lifecycle rule,
# which needs this grant.
resource "oci_identity_policy" "lifecycle" {
  compartment_id = oci_identity_compartment.namuroh.id
  name           = "namuroh-backup-lifecycle"
  description    = "Object Storage applies the backup bucket's lifecycle rule (ADR 0009)"
  statements = [
    "Allow service objectstorage-${var.region} to manage object-family in ${local.compartment}",
  ]
}
