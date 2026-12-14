data "oci_identity_availability_domains" "ads" {
  compartment_id = var.tenancy_ocid
}

data "oci_core_images" "ubuntu" {
  compartment_id           = var.tenancy_ocid
  operating_system         = "Canonical Ubuntu"
  operating_system_version = "26.04 Minimal aarch64"
  shape                    = "VM.Standard.A1.Flex"
  sort_by                  = "TIMECREATED"
  sort_order               = "DESC"
}

locals {
  # San Jose has a single availability domain.
  availability_domain = data.oci_identity_availability_domains.ads.availability_domains[0].name
}

resource "oci_core_instance" "namuroh" {
  compartment_id      = oci_identity_compartment.namuroh.id
  availability_domain = local.availability_domain
  display_name        = "namuroh"
  shape               = "VM.Standard.A1.Flex"

  shape_config {
    ocpus         = var.ocpus
    memory_in_gbs = var.memory_gbs
  }

  source_details {
    source_type             = "image"
    source_id               = data.oci_core_images.ubuntu.images[0].id
    boot_volume_size_in_gbs = var.boot_volume_gbs
    boot_volume_vpus_per_gb = 10
  }

  # The public address is the reserved IP below, not an ephemeral one.
  create_vnic_details {
    subnet_id        = oci_core_subnet.public.id
    assign_public_ip = false
    hostname_label   = "namuroh"
    display_name     = "namuroh-vnic"
  }

  # No user_data: everything beyond the SSH key is set up over SSH, so no
  # secret ends up in instance metadata.
  metadata = {
    ssh_authorized_keys = var.ssh_public_key
  }

  # The VM's CPU, memory, disk and network in OCI Monitoring, free.
  agent_config {
    plugins_config {
      name          = "Compute Instance Monitoring"
      desired_state = "ENABLED"
    }
  }

  is_pv_encryption_in_transit_enabled = true

  instance_options {
    # Instance metadata only through IMDSv2. Containers are also cut off from
    # it by the VM's firewall (ADR 0013).
    are_legacy_imds_endpoints_disabled = true
  }

  # Destroying the instance must not leave an orphaned boot volume.
  preserve_boot_volume = false

  lifecycle {
    # A newer image build must never replace the running server; it is
    # patched in place.
    ignore_changes = [source_details[0].source_id]
  }
}

# The reserved public IP (ADR 0014): DNS points at it, and the database's
# allow list holds it (ADR 0001). It outlives the instance, so a rebuilt VM
# takes it over and nothing else changes.
data "oci_core_vnic_attachments" "namuroh" {
  compartment_id = oci_identity_compartment.namuroh.id
  instance_id    = oci_core_instance.namuroh.id
}

data "oci_core_private_ips" "namuroh" {
  vnic_id = data.oci_core_vnic_attachments.namuroh.vnic_attachments[0].vnic_id
}

resource "oci_core_public_ip" "namuroh" {
  compartment_id = oci_identity_compartment.namuroh.id
  display_name   = "namuroh-ip"
  lifetime       = "RESERVED"
  private_ip_id  = data.oci_core_private_ips.namuroh.private_ips[0].id

  lifecycle {
    # DNS and the database's allow list depend on this address.
    prevent_destroy = true
  }
}
