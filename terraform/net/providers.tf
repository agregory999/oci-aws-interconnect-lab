provider "aws" {
  region              = var.aws_region
  allowed_account_ids = [var.aws_expected_account_id]
  default_tags {
    tags = local.tags
  }
}

provider "oci" {
  region              = var.oci_region
  tenancy_ocid        = var.oci_tenancy_ocid
  config_file_profile = var.oci_profile
  auth                = var.oci_auth
}

provider "awscc" {
  region = var.aws_region
}

locals {
  has_oci_proposal    = var.net_phase != "foundation"
  has_aws_acceptance  = contains(["aws-acceptance", "interconnect"], var.net_phase)
  has_circuit_routing = var.net_phase == "interconnect"
  tags = {
    LabId   = var.lab_id
    Stack   = "net"
    Project = "oci-aws-interconnect-lab"
  }
  dns_label = "lab${substr(sha256(var.lab_id), 0, 8)}"
}
