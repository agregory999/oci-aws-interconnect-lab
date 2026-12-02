# Stateful echo-request rules; replies are permitted by connection tracking.
resource "aws_vpc_security_group_ingress_rule" "rtt" {
  count             = length(var.pairs)
  security_group_id = aws_security_group.receiver.id
  cidr_ipv4         = "${var.pairs[count.index].oci_ip}/32"
  ip_protocol       = "icmp"
  from_port         = 8
  to_port           = 0
}
resource "aws_vpc_security_group_egress_rule" "rtt" {
  count             = length(var.pairs)
  security_group_id = aws_security_group.receiver.id
  cidr_ipv4         = "${var.pairs[count.index].oci_ip}/32"
  ip_protocol       = "icmp"
  from_port         = 8
  to_port           = 0
}
resource "oci_core_network_security_group" "rtt" {
  count          = length(var.pairs)
  compartment_id = var.oci_compartment_ocid
  vcn_id         = var.network.oci_vcn_id
  display_name   = "${var.lab_id}-bw-rtt-${count.index + 1}"
  freeform_tags  = local.tags
}
resource "oci_core_network_security_group_security_rule" "rtt" {
  count                     = length(var.pairs)
  network_security_group_id = oci_core_network_security_group.rtt[count.index].id
  direction                 = "INGRESS"
  protocol                  = "1"
  source                    = "${var.pairs[count.index].aws_ip}/32"
  source_type               = "CIDR_BLOCK"
  stateless                 = false
  icmp_options {
    type = 8
    code = 0
  }
}
