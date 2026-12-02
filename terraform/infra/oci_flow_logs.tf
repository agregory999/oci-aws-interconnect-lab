data "oci_core_vnic_attachments" "probe" {
  compartment_id      = var.oci_compartment_ocid
  availability_domain = var.availability_domain
  instance_id         = oci_core_instance.probe.id
}

locals {
  probe_vnic_id = one([for attachment in data.oci_core_vnic_attachments.probe.vnic_attachments : attachment.vnic_id
  if attachment.state == "ATTACHED" && attachment.nic_index == 0])
}

resource "oci_logging_log_group" "flow" {
  compartment_id = var.oci_compartment_ocid
  display_name   = "${var.lab_id}-flow"
  description    = "Probe VNIC cross-cloud HTTPS flow logs"
  freeform_tags  = local.tags
}

resource "oci_core_capture_filter" "flow" {
  compartment_id = var.oci_compartment_ocid
  display_name   = "${var.lab_id}-cross-cloud-https"
  filter_type    = "FLOWLOG"
  freeform_tags  = local.tags

  flow_log_capture_filter_rules {
    priority         = 0
    is_enabled       = true
    rule_action      = "INCLUDE"
    flow_log_type    = "ALL"
    sampling_rate    = 1
    protocol         = "6"
    source_cidr      = local.net.oci_probe_subnet_cidr
    destination_cidr = local.net.aws_endpoint_subnet_cidr
    tcp_options {
      destination_port_range {
        min = 443
        max = 443
      }
    }
  }
  flow_log_capture_filter_rules {
    priority         = 1
    is_enabled       = true
    rule_action      = "INCLUDE"
    flow_log_type    = "ALL"
    sampling_rate    = 1
    protocol         = "6"
    source_cidr      = local.net.aws_endpoint_subnet_cidr
    destination_cidr = local.net.oci_probe_subnet_cidr
    tcp_options {
      source_port_range {
        min = 443
        max = 443
      }
    }
  }
  flow_log_capture_filter_rules {
    priority      = 9
    is_enabled    = true
    rule_action   = "EXCLUDE"
    flow_log_type = "ALL"
    sampling_rate = 1
  }
}

resource "oci_logging_log" "probe_flow" {
  display_name       = "${var.lab_id}-probe-vnic"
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
      category    = "vnic"
      resource    = local.probe_vnic_id
      parameters = {
        capture_filter      = oci_core_capture_filter.flow.id
        enablementPointType = "VNIC OCID"
      }
    }
  }
}
