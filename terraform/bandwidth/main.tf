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
  tags = { LabId = var.lab_id, Stack = "bandwidth", Project = "oci-aws-interconnect-lab" }
}
resource "aws_key_pair" "test" {
  key_name   = "${var.lab_id}-bandwidth"
  public_key = var.ssh_public_key
}
resource "aws_vpc_endpoint" "packages" {
  vpc_id            = var.network.aws_vpc_id
  service_name      = "com.amazonaws.${var.aws_region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [var.network.aws_endpoint_route_table_id]
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect   = "Allow", Principal = "*", Action = ["s3:GetObject"],
    Resource = ["arn:aws:s3:::al2023-repos-${var.aws_region}-de612dc2/*"]
  }] })
  tags = { Name = "${var.lab_id}-bandwidth-packages" }
}
resource "aws_security_group" "receiver" {
  name        = "${var.lab_id}-bandwidth"
  description = "Private iperf3 and SSH from paired OCI clients"
  vpc_id      = var.network.aws_vpc_id
}
resource "aws_vpc_security_group_ingress_rule" "ssh" {
  count             = length(var.pairs)
  security_group_id = aws_security_group.receiver.id
  cidr_ipv4         = "${var.pairs[count.index].oci_ip}/32"
  ip_protocol       = "tcp"
  from_port         = 22
  to_port           = 22
}
resource "aws_vpc_security_group_ingress_rule" "iperf" {
  count             = length(var.pairs)
  security_group_id = aws_security_group.receiver.id
  cidr_ipv4         = "${var.pairs[count.index].oci_ip}/32"
  ip_protocol       = "tcp"
  from_port         = 5201
  to_port           = 5201
}
resource "aws_vpc_security_group_egress_rule" "packages" {
  security_group_id = aws_security_group.receiver.id
  prefix_list_id    = aws_vpc_endpoint.packages.prefix_list_id
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}
resource "aws_instance" "receiver" {
  count                       = length(var.pairs)
  ami                         = var.aws_ami_id
  instance_type               = var.aws_instance_type
  subnet_id                   = var.network.aws_endpoint_subnet_id
  private_ip                  = var.pairs[count.index].aws_ip
  associate_public_ip_address = false
  vpc_security_group_ids      = [aws_security_group.receiver.id]
  key_name                    = aws_key_pair.test.key_name
  monitoring                  = true
  user_data = templatefile("${path.module}/aws-bootstrap.sh", {
    sample_b64 = filebase64("${path.module}/../../app/bandwidth/sample.py")
  })
  user_data_replace_on_change = true
  metadata_options {
    http_tokens                 = "required"
    http_endpoint               = "enabled"
    http_put_response_hop_limit = 1
  }
  root_block_device {
    volume_type           = "gp3"
    volume_size           = 10
    encrypted             = true
    delete_on_termination = true
  }
  tags       = { Name = "${var.lab_id}-bw-aws-${count.index + 1}", Pair = tostring(count.index + 1) }
  depends_on = [aws_vpc_endpoint.packages, aws_vpc_security_group_egress_rule.packages]
  lifecycle {
    precondition {
      condition     = var.network.interconnect_ready
      error_message = "Shared net must be ready."
    }
  }
}
resource "oci_core_instance" "client" {
  count               = length(var.pairs)
  compartment_id      = var.oci_compartment_ocid
  availability_domain = var.availability_domain
  display_name        = "${var.lab_id}-bw-oci-${count.index + 1}"
  shape               = "VM.Standard.E4.Flex"
  shape_config {
    ocpus         = var.oci_ocpus
    memory_in_gbs = var.oci_memory_gbs
  }
  create_vnic_details {
    subnet_id        = var.network.oci_probe_subnet_id
    private_ip       = var.pairs[count.index].oci_ip
    assign_public_ip = true
    display_name     = "${var.lab_id}-bw-${count.index + 1}"
    nsg_ids          = [oci_core_network_security_group.rtt[count.index].id]
  }
  source_details {
    source_type             = "image"
    source_id               = var.oci_image_id
    boot_volume_size_in_gbs = 50
  }
  # Cloud-init is creation-time configuration. Runtime client revisions are
  # executed in memory by the runner and must not replace an existing probe.
  # Rebuild the bandwidth stack explicitly to update installed bootstrap files.
  lifecycle {
    ignore_changes = [metadata["user_data"]]
  }
  preserve_boot_volume = false
  metadata = {
    ssh_authorized_keys = var.ssh_public_key
    user_data = base64encode(templatefile("${path.module}/oci-bootstrap.yaml", {
      sample_b64 = filebase64("${path.module}/../../app/bandwidth/sample.py")
      client_b64 = filebase64("${path.module}/../../app/bandwidth/client.py")
    }))
  }
  freeform_tags = merge(local.tags, { Pair = tostring(count.index + 1) })
  timeouts {
    create = "20m"
    delete = "20m"
  }
}
data "oci_core_vnic_attachments" "client" {
  count               = length(var.pairs)
  compartment_id      = var.oci_compartment_ocid
  availability_domain = var.availability_domain
  instance_id         = oci_core_instance.client[count.index].id
}
