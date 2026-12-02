data "oci_core_vnic_attachments" "probe" {
  compartment_id      = var.oci_compartment_ocid
  availability_domain = var.availability_domain
  instance_id         = oci_core_instance.probe.id
}

locals {
  probe_vnic_id = one([for attachment in data.oci_core_vnic_attachments.probe.vnic_attachments : attachment.vnic_id
  if attachment.state == "ATTACHED" && attachment.nic_index == 0])
}
