output "network" {
  description = "Network contract, excluding activation keys. A successful OCI proposal does not imply cross-cloud connectivity."
  value = {
    contract_version = 1
    phase            = var.net_phase
    interconnect_ready = local.has_circuit_routing ? (
      awscc_interconnect_connection.acceptance[0].state == "available" &&
      awscc_interconnect_connection.acceptance[0].bandwidth == "500Mbps" &&
      awscc_interconnect_connection.acceptance[0].billing_tier == 1 &&
      data.oci_core_virtual_circuit.connected[0].state == "PROVISIONED" &&
      data.oci_core_virtual_circuit.connected[0].bgp_session_state == "UP" &&
      oci_core_drg_attachment_management.interconnect[0].state == "ATTACHED"
    ) : false
    lab_id                             = var.lab_id
    aws_account_id                     = data.aws_caller_identity.operator.account_id
    aws_region                         = var.aws_region
    aws_vpc_id                         = aws_vpc.lab.id
    aws_vpc_cidr                       = var.aws_vpc_cidr
    aws_endpoint_subnet_id             = aws_subnet.endpoint.id
    aws_endpoint_subnet_cidr           = var.aws_endpoint_subnet_cidr
    aws_endpoint_route_table_id        = aws_route_table.endpoint.id
    aws_vgw_id                         = aws_vpn_gateway.lab.id
    aws_dxgw_id                        = aws_dx_gateway.lab.id
    oci_tenancy_ocid                   = var.oci_tenancy_ocid
    oci_compartment_ocid               = data.oci_identity_compartment.lab.id
    oci_region                         = var.oci_region
    oci_vcn_id                         = oci_core_vcn.lab.id
    oci_vcn_cidr                       = var.oci_vcn_cidr
    oci_probe_subnet_id                = oci_core_subnet.probe.id
    oci_probe_subnet_cidr              = var.oci_probe_subnet_cidr
    oci_drg_id                         = oci_core_drg.lab.id
    oci_vcn_attachment_id              = oci_core_drg_attachment.vcn.id
    oci_drg_from_interconnect_table_id = oci_core_drg_route_table.from_interconnect.id
    oci_virtual_circuit_id             = one(oci_core_virtual_circuit.aws[*].id)
    oci_virtual_circuit_state          = local.has_aws_acceptance ? data.oci_core_virtual_circuit.connected[0].state : one(oci_core_virtual_circuit.aws[*].state)
    oci_virtual_circuit_bgp_state      = local.has_aws_acceptance ? data.oci_core_virtual_circuit.connected[0].bgp_session_state : one(oci_core_virtual_circuit.aws[*].bgp_session_state)
    oci_virtual_circuit_bandwidth      = one(oci_core_virtual_circuit.aws[*].bandwidth_shape_name)
    aws_interconnect_id                = one(awscc_interconnect_connection.acceptance[*].connection_id)
    aws_interconnect_arn               = one(awscc_interconnect_connection.acceptance[*].arn)
    aws_interconnect_state             = one(awscc_interconnect_connection.acceptance[*].state)
    aws_interconnect_bandwidth         = one(awscc_interconnect_connection.acceptance[*].bandwidth)
    aws_interconnect_billing_tier      = one(awscc_interconnect_connection.acceptance[*].billing_tier)
    oci_circuit_attachment_id          = one(oci_core_drg_attachment_management.interconnect[*].id)
  }
}
