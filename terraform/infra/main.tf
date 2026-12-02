provider "aws" {
  region              = var.aws_region
  allowed_account_ids = [var.aws_expected_account_id]
  default_tags { tags = local.tags }
}
provider "oci" {
  region              = var.oci_region
  tenancy_ocid        = var.oci_tenancy_ocid
  config_file_profile = var.oci_profile
  auth                = var.oci_auth
}
locals {
  net  = var.network
  tags = { LabId = var.lab_id, Stack = "infra", Project = "oci-aws-interconnect-lab" }
  net_valid = (local.net.interconnect_ready && local.net.lab_id == var.lab_id &&
    local.net.aws_account_id == var.aws_expected_account_id && local.net.oci_tenancy_ocid == var.oci_tenancy_ocid &&
  local.net.oci_compartment_ocid == var.oci_compartment_ocid && local.net.aws_region == var.aws_region && local.net.oci_region == var.oci_region)
}
resource "aws_cloudwatch_log_group" "lambda" {
  name              = "/aws/lambda/${var.function_name}"
  retention_in_days = var.log_retention_days
}
resource "aws_cloudwatch_log_group" "flow" {
  name              = "/aws/vpc/${var.lab_id}"
  retention_in_days = var.log_retention_days
}
resource "aws_lambda_function" "echo" {
  function_name                  = var.function_name
  role                           = var.lambda_role_arn
  runtime                        = "python3.13"
  handler                        = "handler.handler"
  architectures                  = ["x86_64"]
  filename                       = "${path.module}/../../generated/echo.zip"
  source_code_hash               = filebase64sha256("${path.module}/../../generated/echo.zip")
  memory_size                    = var.lambda_memory_mb
  timeout                        = var.lambda_timeout_seconds
  reserved_concurrent_executions = var.lambda_concurrency
  depends_on                     = [aws_cloudwatch_log_group.lambda]
  lifecycle {
    precondition {
      condition     = local.net_valid
      error_message = "A matching, healthy network contract is required before workload provisioning."
    }
  }
}
resource "aws_security_group" "endpoint" {
  name        = "${var.lab_id}-lambda-endpoint"
  description = "HTTPS from OCI probe subnet only"
  vpc_id      = local.net.aws_vpc_id
}
resource "aws_vpc_security_group_ingress_rule" "oci_https" {
  security_group_id = aws_security_group.endpoint.id
  cidr_ipv4         = local.net.oci_probe_subnet_cidr
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}
resource "aws_vpc_endpoint" "lambda" {
  vpc_id              = local.net.aws_vpc_id
  service_name        = "com.amazonaws.${var.aws_region}.lambda"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = [local.net.aws_endpoint_subnet_id]
  security_group_ids  = [aws_security_group.endpoint.id]
  private_dns_enabled = false
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect    = "Allow", Principal = "*", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.echo.arn,
    Condition = { ArnEquals = { "aws:PrincipalArn" = var.test_role_arn } }
  }] })
}
resource "aws_flow_log" "endpoint_subnet" {
  iam_role_arn             = var.flow_log_role_arn
  log_destination          = aws_cloudwatch_log_group.flow.arn
  log_destination_type     = "cloud-watch-logs"
  traffic_type             = "ALL"
  subnet_id                = local.net.aws_endpoint_subnet_id
  max_aggregation_interval = 60
}
resource "oci_core_network_security_group" "probe" {
  compartment_id = var.oci_compartment_ocid
  vcn_id         = local.net.oci_vcn_id
  display_name   = "${var.lab_id}-probe"
  freeform_tags  = local.tags
}
resource "oci_core_network_security_group_security_rule" "ssh" {
  network_security_group_id = oci_core_network_security_group.probe.id
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = var.admin_source_cidr
  source_type               = "CIDR_BLOCK"
  stateless                 = false
  tcp_options {
    destination_port_range {
      min = 22
      max = 22
    }
  }
}
resource "oci_core_instance" "probe" {
  compartment_id      = var.oci_compartment_ocid
  availability_domain = var.availability_domain
  display_name        = "${var.lab_id}-probe"
  shape               = var.probe_shape
  freeform_tags       = local.tags
  shape_config {
    ocpus         = var.probe_ocpus
    memory_in_gbs = var.probe_memory_gbs
  }
  create_vnic_details {
    subnet_id        = local.net.oci_probe_subnet_id
    assign_public_ip = true
    nsg_ids          = [oci_core_network_security_group.probe.id]
    display_name     = "${var.lab_id}-probe"
  }
  source_details {
    source_type             = "image"
    source_id               = var.image_ocid
    boot_volume_size_in_gbs = 50
  }
  preserve_boot_volume = false
  metadata = {
    ssh_authorized_keys = var.ssh_public_key
    user_data = base64encode(templatefile("${path.module}/bootstrap.yaml.tftpl", {
      probe_b64        = filebase64("${path.module}/../../app/probe/probe.py")
      requirements_b64 = filebase64("${path.module}/../../app/probe/requirements.txt")
    }))
  }
  lifecycle {
    precondition {
      condition     = local.net_valid
      error_message = "A matching, healthy network contract is required before workload provisioning."
    }
  }
  timeouts {
    create = "20m"
    delete = "20m"
  }
}
