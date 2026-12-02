output "infra" {
  value = {
    contract_version      = 1
    lab_id                = var.lab_id
    function_name         = aws_lambda_function.echo.function_name
    function_arn          = aws_lambda_function.echo.arn
    endpoint_id           = aws_vpc_endpoint.lambda.id
    endpoint_dns          = aws_vpc_endpoint.lambda.dns_entry
    endpoint_eni_ids      = aws_vpc_endpoint.lambda.network_interface_ids
    instance_id           = oci_core_instance.probe.id
    management_ip         = oci_core_instance.probe.public_ip
    private_ip            = oci_core_instance.probe.private_ip
    ssh_user              = "opc"
    lambda_log_group      = aws_cloudwatch_log_group.lambda.name
    flow_log_group        = var.monitoring.aws_log_group
    flow_log_id           = var.monitoring.aws_flow_log_id
    oci_probe_vnic_id     = local.probe_vnic_id
    oci_flow_log_group_id = var.monitoring.oci_log_group_id
    oci_flow_log_id       = var.monitoring.oci_log_id
    oci_capture_filter_id = var.monitoring.oci_capture_filter_id
    monitoring_owner      = "mon"
    application_tested    = false
  }
}
