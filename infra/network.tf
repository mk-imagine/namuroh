locals {
  vcn_cidr    = "10.44.0.0/16"
  subnet_cidr = "10.44.0.0/24"
}

resource "oci_identity_compartment" "namuroh" {
  compartment_id = var.compartment_ocid
  name           = "namuroh"
  description    = "namuroh: production"
  enable_delete  = true
}

resource "oci_core_vcn" "namuroh" {
  compartment_id = oci_identity_compartment.namuroh.id
  display_name   = "namuroh-vcn"
  cidr_blocks    = [local.vcn_cidr]
  dns_label      = "namuroh"
}

resource "oci_core_internet_gateway" "namuroh" {
  compartment_id = oci_identity_compartment.namuroh.id
  vcn_id         = oci_core_vcn.namuroh.id
  display_name   = "namuroh-igw"
}

resource "oci_core_route_table" "public" {
  compartment_id = oci_identity_compartment.namuroh.id
  vcn_id         = oci_core_vcn.namuroh.id
  display_name   = "namuroh-public-rt"

  route_rules {
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_internet_gateway.namuroh.id
  }
}

# The VCN's default security list opens SSH to the world. Strip it so nothing
# can pick it up by accident; the subnet uses namuroh-sl below instead.
resource "oci_core_default_security_list" "default" {
  manage_default_resource_id = oci_core_vcn.namuroh.default_security_list_id
  display_name               = "namuroh-default-sl (unused, no rules)"
}

resource "oci_core_security_list" "namuroh" {
  compartment_id = oci_identity_compartment.namuroh.id
  vcn_id         = oci_core_vcn.namuroh.id
  display_name   = "namuroh-sl"

  egress_security_rules {
    protocol    = "all"
    destination = "0.0.0.0/0"
  }

  # HTTPS, and HTTP for Let's Encrypt's check and the redirect to HTTPS
  # (ADR 0014). The reverse proxy (#35) answers both.
  dynamic "ingress_security_rules" {
    for_each = [80, 443]
    content {
      protocol = "6" # TCP
      source   = "0.0.0.0/0"
      tcp_options {
        min = ingress_security_rules.value
        max = ingress_security_rules.value
      }
    }
  }

  # WireGuard: admins' way in (decided 2026-12-14).
  ingress_security_rules {
    protocol = "17" # UDP
    source   = "0.0.0.0/0"
    udp_options {
      min = var.wireguard_port
      max = var.wireguard_port
    }
  }

  # Path MTU discovery ("fragmentation needed"), which tunnels depend on.
  ingress_security_rules {
    protocol = "1" # ICMP
    source   = "0.0.0.0/0"
    icmp_options {
      type = 3
      code = 4
    }
  }

  dynamic "ingress_security_rules" {
    for_each = var.allow_public_ssh ? [1] : []
    content {
      protocol = "6" # TCP
      source   = var.ssh_source_cidr
      tcp_options {
        min = 22
        max = 22
      }
    }
  }
}

resource "oci_core_subnet" "public" {
  compartment_id    = oci_identity_compartment.namuroh.id
  vcn_id            = oci_core_vcn.namuroh.id
  display_name      = "namuroh-public"
  cidr_block        = local.subnet_cidr
  dns_label         = "pub"
  route_table_id    = oci_core_route_table.public.id
  security_list_ids = [oci_core_security_list.namuroh.id]
}
