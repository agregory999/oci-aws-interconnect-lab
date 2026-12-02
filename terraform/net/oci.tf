data "oci_identity_compartment" "lab" {
  id = var.oci_compartment_ocid
}

resource "oci_core_vcn" "lab" {
  compartment_id = var.oci_compartment_ocid
  cidr_blocks    = [var.oci_vcn_cidr]
  display_name   = "${var.lab_id}-vcn"
  dns_label      = local.dns_label
  freeform_tags  = local.tags
}

resource "oci_core_internet_gateway" "management" {
  compartment_id = var.oci_compartment_ocid
  vcn_id         = oci_core_vcn.lab.id
  display_name   = "${var.lab_id}-management"
  enabled        = true
  freeform_tags  = local.tags
}

resource "oci_core_drg" "lab" {
  compartment_id = var.oci_compartment_ocid
  display_name   = "${var.lab_id}-drg"
  freeform_tags  = local.tags
}

# Traffic entering from the probe VCN may learn only virtual-circuit routes.
resource "oci_core_drg_route_distribution" "from_vcn" {
  drg_id            = oci_core_drg.lab.id
  distribution_type = "IMPORT"
  display_name      = "${var.lab_id}-import-circuit"
  freeform_tags     = local.tags
}

resource "oci_core_drg_route_distribution_statement" "from_vcn" {
  drg_route_distribution_id = oci_core_drg_route_distribution.from_vcn.id
  action                    = "ACCEPT"
  priority                  = 10
  match_criteria {
    match_type      = "DRG_ATTACHMENT_TYPE"
    attachment_type = "VIRTUAL_CIRCUIT"
  }
}

resource "oci_core_drg_route_table" "from_vcn" {
  drg_id                           = oci_core_drg.lab.id
  import_drg_route_distribution_id = oci_core_drg_route_distribution.from_vcn.id
  display_name                     = "${var.lab_id}-from-vcn"
  is_ecmp_enabled                  = true
  freeform_tags                    = local.tags
}

# Reserved for the later circuit attachment; it learns only this DRG's VCNs.
resource "oci_core_drg_route_distribution" "from_interconnect" {
  drg_id            = oci_core_drg.lab.id
  distribution_type = "IMPORT"
  display_name      = "${var.lab_id}-import-vcn"
  freeform_tags     = local.tags
}

resource "oci_core_drg_route_distribution_statement" "from_interconnect" {
  drg_route_distribution_id = oci_core_drg_route_distribution.from_interconnect.id
  action                    = "ACCEPT"
  priority                  = 10
  match_criteria {
    match_type      = "DRG_ATTACHMENT_TYPE"
    attachment_type = "VCN"
  }
}

resource "oci_core_drg_route_table" "from_interconnect" {
  drg_id                           = oci_core_drg.lab.id
  import_drg_route_distribution_id = oci_core_drg_route_distribution.from_interconnect.id
  display_name                     = "${var.lab_id}-from-interconnect"
  is_ecmp_enabled                  = true
  freeform_tags                    = local.tags
}

resource "oci_core_drg_attachment" "vcn" {
  drg_id             = oci_core_drg.lab.id
  drg_route_table_id = oci_core_drg_route_table.from_vcn.id
  display_name       = "${var.lab_id}-vcn"
  freeform_tags      = local.tags
  network_details {
    id             = oci_core_vcn.lab.id
    type           = "VCN"
    vcn_route_type = "SUBNET_CIDRS"
  }
  depends_on = [oci_core_drg_route_distribution_statement.from_vcn]
}

resource "oci_core_route_table" "probe" {
  compartment_id = var.oci_compartment_ocid
  vcn_id         = oci_core_vcn.lab.id
  display_name   = "${var.lab_id}-probe"
  freeform_tags  = local.tags
  route_rules {
    destination       = var.aws_vpc_cidr
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_drg.lab.id
    description       = "Private AWS destination; circuit is a later phase"
  }
  route_rules {
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_internet_gateway.management.id
    description       = "Probe management and bootstrap"
  }
}

resource "oci_core_security_list" "probe" {
  compartment_id = var.oci_compartment_ocid
  vcn_id         = oci_core_vcn.lab.id
  display_name   = "${var.lab_id}-probe"
  freeform_tags  = local.tags
  ingress_security_rules {
    protocol    = "6"
    source      = var.admin_source_cidr
    source_type = "CIDR_BLOCK"
    stateless   = false
    description = "Operator SSH only"
    tcp_options {
      min = 22
      max = 22
    }
  }
  egress_security_rules {
    protocol         = "all"
    destination      = "0.0.0.0/0"
    destination_type = "CIDR_BLOCK"
    stateless        = false
    description      = "Probe bootstrap, DNS, and private AWS client connections"
  }
}

resource "oci_core_subnet" "probe" {
  compartment_id             = var.oci_compartment_ocid
  vcn_id                     = oci_core_vcn.lab.id
  cidr_block                 = var.oci_probe_subnet_cidr
  display_name               = "${var.lab_id}-probe"
  dns_label                  = "probe"
  prohibit_public_ip_on_vnic = false
  route_table_id             = oci_core_route_table.probe.id
  security_list_ids          = [oci_core_security_list.probe.id]
  freeform_tags              = local.tags
}
