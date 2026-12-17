# The data volume (Stage 0, #68): Docker's data at /data (images, logs, and
# the named volumes for Redis's sessions and the proxy's certificates). It
# outlives the instance, and a rebuild moves it to the new VM.
resource "oci_core_volume" "data" {
  compartment_id      = oci_identity_compartment.namuroh.id
  availability_domain = local.availability_domain
  display_name        = "namuroh-data"
  size_in_gbs         = var.data_volume_gbs
  vpus_per_gb         = 10 # Balanced, the Always Free performance level

  lifecycle {
    # Remove this guard deliberately before any change that would replace it.
    prevent_destroy = true
  }
}

resource "oci_core_volume_attachment" "data" {
  attachment_type                     = "paravirtualized"
  instance_id                         = oci_core_instance.namuroh.id
  volume_id                           = oci_core_volume.data.id
  display_name                        = "namuroh-data-attachment"
  is_pv_encryption_in_transit_enabled = true
}

# The nightly backups' bucket (ADR 0009): private, Standard tier, in the home
# region. The database writes to it but can't delete; the lifecycle rule
# deletes old backups.
data "oci_objectstorage_namespace" "ns" {
  compartment_id = var.tenancy_ocid
}

resource "oci_objectstorage_bucket" "backups" {
  compartment_id = oci_identity_compartment.namuroh.id
  namespace      = data.oci_objectstorage_namespace.ns.namespace
  name           = "namuroh-backups"
  access_type    = "NoPublicAccess"
  storage_tier   = "Standard"
  versioning     = "Disabled"
}

# Two tiers (ADR 0009, #49): each night's dump under nightly/, and the first
# good one of each month under monthly/ too; and the backup of Keycloak's
# schema before each upgrade, under pre-upgrade/ (ADR 0004, #206). Each
# folder has its own rule.
resource "oci_objectstorage_object_lifecycle_policy" "backups" {
  namespace = data.oci_objectstorage_namespace.ns.namespace
  bucket    = oci_objectstorage_bucket.backups.name

  rules {
    name        = "delete-old-nightly-backups"
    action      = "DELETE"
    is_enabled  = true
    time_amount = var.backup_nightly_days
    time_unit   = "DAYS"
    target      = "objects"
    object_name_filter {
      inclusion_prefixes = ["nightly/"]
    }
  }

  rules {
    name        = "delete-old-monthly-backups"
    action      = "DELETE"
    is_enabled  = true
    time_amount = var.backup_monthly_days
    time_unit   = "DAYS"
    target      = "objects"
    object_name_filter {
      inclusion_prefixes = ["monthly/"]
    }
  }

  rules {
    name        = "delete-old-pre-upgrade-backups"
    action      = "DELETE"
    is_enabled  = true
    time_amount = var.backup_pre_upgrade_days
    time_unit   = "DAYS"
    target      = "objects"
    object_name_filter {
      inclusion_prefixes = ["pre-upgrade/"]
    }
  }
}
