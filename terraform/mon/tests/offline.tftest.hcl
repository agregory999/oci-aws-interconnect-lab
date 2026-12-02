mock_provider "aws" {}
mock_provider "oci" {}
variables {
  lab_id                  = "test-interconnect"
  aws_region              = "us-east-1"
  aws_expected_account_id = "123456789012"
  oci_region              = "us-ashburn-1"
  oci_tenancy_ocid        = "ocid1.tenancy.oc1..test"
  oci_compartment_ocid    = "ocid1.compartment.oc1..test"
  oci_profile             = "TEST"
  oci_auth                = "APIKey"
  flow_log_role_arn       = "arn:aws:iam::123456789012:role/TestFlowLogs"
  network = {
    aws_vpc_id             = "vpc-0123456789abcdef0"
    aws_interconnect_id    = "mcc-test"
    oci_vcn_id             = "ocid1.vcn.oc1.iad.test"
    oci_virtual_circuit_id = "ocid1.virtualcircuit.oc1.iad.test"
  }
}
run "all_tests_share_network_capture" {
  command = plan
  assert {
    condition     = aws_flow_log.vpc.vpc_id == var.network.aws_vpc_id && aws_flow_log.vpc.traffic_type == "ALL" && aws_flow_log.vpc.max_aggregation_interval == 60
    error_message = "AWS logging must cover all traffic in the lab VPC."
  }
  assert {
    condition     = one(oci_logging_log.vcn.configuration).source[0].category == "vcn" && one(oci_logging_log.vcn.configuration).source[0].resource == var.network.oci_vcn_id
    error_message = "OCI enablement must target the VCN, not a test VNIC."
  }
  assert {
    condition     = length(oci_core_capture_filter.flow.flow_log_capture_filter_rules) == 1 && one(oci_core_capture_filter.flow.flow_log_capture_filter_rules).sampling_rate == 1 && one(oci_core_capture_filter.flow.flow_log_capture_filter_rules).rule_action == "INCLUDE" && one(oci_core_capture_filter.flow.flow_log_capture_filter_rules).flow_log_type == "ALL"
    error_message = "Capture every accepted/rejected flow, without protocol restrictions."
  }
  assert {
    condition     = strcontains(aws_cloudwatch_dashboard.network.dashboard_body, "LabId") && !strcontains(aws_cloudwatch_dashboard.network.dashboard_body, "i-012345")
    error_message = "Shared dashboard must discover tagged VMs without test-specific instance IDs."
  }
}
