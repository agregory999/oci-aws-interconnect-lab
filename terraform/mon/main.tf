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
  tags = { LabId = var.lab_id, Stack = "mon", Project = "oci-aws-interconnect-lab" }
}
resource "aws_cloudwatch_log_group" "flow" {
  name              = "/aws/vpc/${var.lab_id}"
  retention_in_days = 3
}
resource "aws_flow_log" "vpc" {
  iam_role_arn             = var.flow_log_role_arn
  log_destination          = aws_cloudwatch_log_group.flow.arn
  log_destination_type     = "cloud-watch-logs"
  traffic_type             = "ALL"
  vpc_id                   = var.network.aws_vpc_id
  max_aggregation_interval = 60
}
resource "oci_logging_log_group" "flow" {
  compartment_id = var.oci_compartment_ocid
  display_name   = "${var.lab_id}-flow"
  description    = "Shared VCN flow logs for all lab tests"
  freeform_tags  = local.tags
}
resource "oci_core_capture_filter" "flow" {
  compartment_id = var.oci_compartment_ocid
  display_name   = "${var.lab_id}-all-flows"
  filter_type    = "FLOWLOG"
  freeform_tags  = local.tags
  flow_log_capture_filter_rules {
    priority      = 0
    is_enabled    = true
    rule_action   = "INCLUDE"
    flow_log_type = "ALL"
    sampling_rate = 1
  }
}
resource "oci_logging_log" "vcn" {
  display_name       = "${var.lab_id}-vcn"
  log_group_id       = oci_logging_log_group.flow.id
  log_type           = "SERVICE"
  is_enabled         = true
  retention_duration = 30
  freeform_tags      = local.tags
  configuration {
    compartment_id = var.oci_compartment_ocid
    source {
      source_type = "OCISERVICE"
      service     = "flowlogs"
      category    = "vcn"
      resource    = var.network.oci_vcn_id
      parameters = {
        capture_filter      = oci_core_capture_filter.flow.id
        enablementPointType = "VCN"
      }
    }
  }
}
resource "aws_cloudwatch_dashboard" "network" {
  dashboard_name = "${var.lab_id}-network"
  dashboard_body = jsonencode({ start = "-PT1H", periodOverride = "inherit", widgets = concat([
    for index, kind in ["bitrate", "utilization"] : {
      type = "metric", x = index * 12, y = 0, width = 12, height = 6,
      properties = {
        title = "Shared Interconnect ${kind}", region = var.aws_region, view = "timeSeries", period = 60, stat = "Average",
        metrics = [for metric in(kind == "bitrate" ? ["ConnectionBpsIngress", "ConnectionBpsEgress"] : ["ConnectionUtilizationIngress", "ConnectionUtilizationEgress"]) :
        ["AWS/Interconnect", metric, "InterconnectId", var.network.aws_interconnect_id]]
      }
    }
    ], [
    for index, metric in ["NetworkIn", "NetworkOut", "CPUUtilization"] : {
      type = "explorer", x = 0, y = 6 + index * 6, width = 24, height = 6,
      properties = {
        title         = "Lab EC2 ${metric} (network: bytes per minute; CPU: percent)", region = var.aws_region, period = 60,
        metrics       = [{ metricName = metric, resourceType = "AWS::EC2::Instance", stat = metric == "CPUUtilization" ? "Average" : "Sum" }],
        labels        = [{ key = "LabId", value = var.lab_id }], splitBy = "InstanceId",
        widgetOptions = { view = "timeSeries", stacked = false, widgetsPerRow = 2, rowsPerPage = 4 }
      }
    }
  ]) })
}
