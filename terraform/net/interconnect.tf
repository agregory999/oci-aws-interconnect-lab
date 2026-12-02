data "oci_core_fast_connect_provider_services" "interconnect" {
  count          = local.has_oci_proposal ? 1 : 0
  compartment_id = var.oci_tenancy_ocid
  filter {
    name   = "provider_name"
    values = ["aws"]
  }
  filter {
    name   = "provider_service_name"
    values = ["OCI AWS Interconnect"]
  }
}

locals {
  aws_provider_service = local.has_oci_proposal ? one(data.oci_core_fast_connect_provider_services.interconnect[0].fast_connect_provider_services) : null
}

data "oci_core_virtual_circuit_bandwidth_shapes" "interconnect" {
  count               = local.has_oci_proposal ? 1 : 0
  provider_service_id = local.aws_provider_service.id
}

resource "oci_core_virtual_circuit" "aws" {
  # The service-owned circuit attachment keeps this table in use until the
  # circuit is deleted; removing attachment management does not remove it.
  depends_on = [oci_core_drg_route_table.from_interconnect]

  count                  = local.has_oci_proposal ? 1 : 0
  compartment_id         = var.oci_compartment_ocid
  type                   = "PRIVATE"
  display_name           = "${var.lab_id}-aws-interconnect"
  bandwidth_shape_name   = "500 Mbps"
  gateway_id             = oci_core_drg.lab.id
  provider_service_id    = local.aws_provider_service.id
  provider_remote_region = var.aws_region
  remote_account_id      = var.aws_expected_account_id
  region                 = var.oci_region
  freeform_tags          = local.tags

  # OCI initiates. No input service key: the operator retrieves the generated
  # activation key from the console before a separate Terraform AWS acceptance.
  lifecycle {
    precondition {
      condition     = local.aws_provider_service.type == "LAYER3" && contains(local.aws_provider_service.supported_virtual_circuit_types, "PRIVATE")
      error_message = "The discovered AWS service is not the expected private Layer 3 interconnect."
    }
    precondition {
      condition     = anytrue([for shape in data.oci_core_virtual_circuit_bandwidth_shapes.interconnect[0].virtual_circuit_bandwidth_shapes : shape.name == "500 Mbps" && shape.bandwidth_in_mbps == 500])
      error_message = "The discovered AWS interconnect does not offer the required 500 Mbps shape."
    }
  }

  timeouts {
    create = "30m"
    update = "30m"
    delete = "30m"
  }
}

resource "awscc_interconnect_connection" "acceptance" {
  count          = local.has_aws_acceptance ? 1 : 0
  activation_key = var.activation_key_file == "" ? null : sensitive(trimspace(file(var.activation_key_file)))
  attach_point = {
    direct_connect_gateway = aws_dx_gateway.lab.id
  }
  description = "${var.lab_id}-oci"
  tags        = [for key, value in local.tags : { key = key, value = value }]

  # The key is handed off outside the dependency graph. Keep the lifecycle
  # dependency explicit so AWS is removed before its OCI initiating resource.
  depends_on = [oci_core_virtual_circuit.aws, aws_dx_gateway_association.lab]

  lifecycle {
    postcondition {
      condition = self.bandwidth == "500Mbps" && (
        self.state == "available" ? self.billing_tier == 1 : (
          contains(["pending", "requested"], self.state) && (self.billing_tier == null || self.billing_tier == 1)
        )
      )
      error_message = "AWS must report 500Mbps, and once available must report local billing tier 1. Pending is intermediate, not network readiness."
    }
    postcondition {
      condition     = startswith(self.arn, "arn:aws:interconnect:${var.aws_region}:${var.aws_expected_account_id}:connection/") && self.provider_name.cloud_service_provider == "oci"
      error_message = "Accepted AWS connection has an unexpected account, region, or provider."
    }
  }
}

# The virtual-circuit attachment is created by the service after acceptance.
# This resource owns its routing settings, not a second physical attachment.
# Its pinned provider Delete operation relinquishes management without deleting
# the service-owned attachment; the virtual circuit owns that lifecycle.
resource "oci_core_drg_attachment_management" "interconnect" {
  count              = local.has_circuit_routing ? 1 : 0
  compartment_id     = var.oci_compartment_ocid
  attachment_type    = "VIRTUAL_CIRCUIT"
  network_id         = oci_core_virtual_circuit.aws[0].id
  drg_id             = oci_core_drg.lab.id
  drg_route_table_id = oci_core_drg_route_table.from_interconnect.id
  depends_on         = [awscc_interconnect_connection.acceptance, oci_core_drg_route_distribution_statement.from_interconnect]
}

data "oci_core_virtual_circuit" "connected" {
  count              = local.has_aws_acceptance ? 1 : 0
  virtual_circuit_id = oci_core_virtual_circuit.aws[0].id
  depends_on         = [awscc_interconnect_connection.acceptance, oci_core_drg_attachment_management.interconnect]
}
