terraform {
  # OCI Resource Manager runs this stack with Terraform 1.5.x (as namurim's).
  required_version = ">= 1.5.0, < 1.6.0"

  required_providers {
    oci = {
      source = "oracle/oci"
    }
  }
}

provider "oci" {
  region = var.region
}
