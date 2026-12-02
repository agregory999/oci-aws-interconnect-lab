output "monitoring" {
  value = {
    contract_version       = 1
    lab_id                 = var.lab_id
    aws_vpc_id             = var.network.aws_vpc_id
    oci_vcn_id             = var.network.oci_vcn_id
    aws_interconnect_id    = var.network.aws_interconnect_id
    oci_virtual_circuit_id = var.network.oci_virtual_circuit_id
    aws_flow_log_id        = aws_flow_log.vpc.id
    aws_log_group          = aws_cloudwatch_log_group.flow.name
    oci_log_group_id       = oci_logging_log_group.flow.id
    oci_log_id             = oci_logging_log.vcn.id
    oci_capture_filter_id  = oci_core_capture_filter.flow.id
    aws_dashboard_name     = aws_cloudwatch_dashboard.network.dashboard_name
    aws_dashboard_url      = "https://${var.aws_region}.console.aws.amazon.com/cloudwatch/home?region=${var.aws_region}#dashboards:name=${aws_cloudwatch_dashboard.network.dashboard_name}"
  }
}
