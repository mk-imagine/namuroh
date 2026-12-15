# Resource Manager fills in tenancy_ocid, region and compartment_ocid itself.
variable "tenancy_ocid" {
  type = string
}

variable "region" {
  type = string
}

variable "compartment_ocid" {
  description = "Compartment the stack lives in (filled in by Resource Manager). The namuroh compartment is created under it."
  type        = string
}

variable "ssh_public_key" {
  description = "Public key for the ubuntu admin user on the VM."
  type        = string
}

variable "allow_public_ssh" {
  description = "Open TCP 22 from ssh_source_cidr. True only while setting up WireGuard, or for break-glass access; admins otherwise come in over WireGuard."
  type        = bool
  default     = false
}

variable "ssh_source_cidr" {
  description = "Where public SSH is allowed from when allow_public_ssh is true: one address, x.x.x.x/32."
  type        = string
  default     = "255.255.255.255/32"
}

variable "wireguard_port" {
  description = "UDP port WireGuard listens on: admins' only way in (decided 2026-12-14)."
  type        = number
  default     = 51820
}

variable "ocpus" {
  type    = number
  default = 4
}

variable "memory_gbs" {
  type    = number
  default = 24
}

# Always Free block storage is 200 GB in all, boot volumes included, and a
# volume that doesn't fit in what's left is billed in full (Stage 0, #68).
variable "boot_volume_gbs" {
  type    = number
  default = 50
}

variable "data_volume_gbs" {
  type    = number
  default = 75
}

variable "admin_password_secret_id" {
  description = "OCID of the Vault secret holding the database ADMIN's password, made in the console after the first apply (ADR 0013: Terraform never holds a secret's value). Empty: the database isn't created yet."
  type        = string
  default     = ""
}

variable "vm_secret_names" {
  description = "The Vault secrets the VM's deployer may read (ADR 0013), one policy condition each."
  type        = list(string)
  default = [
    "db-admin",
    "db-svc-whoami-owner",
    "db-svc-whoami-runtime",
    "db-svc-keycloak-owner",
    "db-svc-keycloak-runtime",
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

variable "alert_emails" {
  description = "Where alerts go: two addresses (ADR 0015), set in Resource Manager, never in the repository. Each subscription must be confirmed from its inbox."
  type        = list(string)
  default     = []
}

variable "backup_nightly_days" {
  description = "How long the bucket keeps each nightly backup, under nightly/ (ADR 0009, #49)."
  type        = number
  default     = 30
}

variable "backup_monthly_days" {
  description = "How long the bucket keeps each month's first good backup, under monthly/ (ADR 0009, #49)."
  type        = number
  default     = 365
}

variable "identity_domain" {
  description = "The identity domain the dynamic groups live in, as policies name it."
  type        = string
  default     = "Default"
}
