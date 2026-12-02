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
    flow_log_group        = aws_cloudwatch_log_group.flow.name
    flow_log_id           = aws_flow_log.endpoint_subnet.id
    oci_probe_vnic_id     = local.probe_vnic_id
    oci_flow_log_group_id = oci_logging_log_group.flow.id
    oci_flow_log_id       = oci_logging_log.probe_flow.id
    oci_capture_filter_id = oci_core_capture_filter.flow.id
    application_tested    = false
  }
}
