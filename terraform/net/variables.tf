variable "net_phase" {
  description = "Explicit phase; the wrapper remembers the applied phase to prevent accidental circuit removal."
  type        = string
  validation {
    condition     = contains(["foundation", "oci-proposal", "aws-acceptance", "interconnect"], var.net_phase)
    error_message = "Choose foundation, oci-proposal, aws-acceptance, or interconnect."
  }
}

variable "activation_key_file" {
  description = "Private local activation-key file. Only its path is an input variable; the key is marked sensitive."
  type        = string
  default     = ""
}

variable "lab_id" {
  type = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,39}$", var.lab_id))
    error_message = "Use a 3–40 character lowercase lab identifier."
  }
}

variable "aws_region" {
  type = string
  validation {
    condition     = var.aws_region == "us-east-1"
    error_message = "This lab supports AWS us-east-1 only."
  }
}

variable "aws_expected_account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_expected_account_id))
    error_message = "Supply the expected 12-digit AWS account."
  }
}

variable "oci_region" {
  type = string
  validation {
    condition     = var.oci_region == "us-ashburn-1"
    error_message = "This lab supports OCI us-ashburn-1 only."
  }
}

variable "oci_tenancy_ocid" {
  type = string
}

variable "oci_compartment_ocid" {
  type = string
}

variable "oci_profile" {
  type = string
}

variable "oci_auth" {
  type = string
  validation {
    condition     = contains(["APIKey", "SecurityToken"], var.oci_auth)
    error_message = "Use an API-key or security-token OCI profile."
  }
}

variable "aws_vpc_cidr" {
  type = string
}

variable "aws_endpoint_subnet_cidr" {
  type = string
}

variable "oci_vcn_cidr" {
  type = string
}

variable "oci_probe_subnet_cidr" {
  type = string
}

variable "admin_source_cidr" {
  type = string
  validation {
    condition     = can(cidrnetmask(var.admin_source_cidr)) && can(regex("/32$", var.admin_source_cidr))
    error_message = "SSH management requires an IPv4 /32 source address."
  }
}
