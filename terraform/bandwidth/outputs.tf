output "bandwidth" {
  value = {
    rtt_enabled = alltrue(concat(
      [for rule in aws_vpc_security_group_ingress_rule.rtt : rule.id != ""],
      [for rule in aws_vpc_security_group_egress_rule.rtt : rule.id != ""],
      [for rule in oci_core_network_security_group_security_rule.rtt : rule.id != ""]
    ))
    lab_id              = var.lab_id
    dashboard_name      = var.monitoring.aws_dashboard_name
    dashboard_url       = var.monitoring.aws_dashboard_url
    monitoring          = var.monitoring
    monitoring_owner    = "mon"
    package_endpoint_id = aws_vpc_endpoint.packages.id
    pairs = [for index, client in oci_core_instance.client : {
      pair               = index + 1
      aws_instance_id    = aws_instance.receiver[index].id
      aws_eni_id         = aws_instance.receiver[index].primary_network_interface_id
      aws_volume_ids     = [for disk in aws_instance.receiver[index].root_block_device : disk.volume_id]
      aws_private_ip     = aws_instance.receiver[index].private_ip
      oci_instance_id    = client.id
      oci_boot_volume_id = client.boot_volume_id
      oci_management_ip  = client.public_ip
      oci_private_ip     = client.private_ip
      oci_vnic_id        = one([for nic in data.oci_core_vnic_attachments.client[index].vnic_attachments : nic.vnic_id if nic.state == "ATTACHED" && nic.nic_index == 0])
      oci_rtt_nsg_id     = oci_core_network_security_group.rtt[index].id
    }]
  }
}
