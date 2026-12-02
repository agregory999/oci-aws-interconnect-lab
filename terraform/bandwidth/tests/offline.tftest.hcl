# Mocked plans only: no cloud credentials or resource creation.
mock_provider "aws" {}
mock_provider "oci" {}
variables {
  monitoring = {
    aws_dashboard_name = "test-network"
    aws_dashboard_url  = "https://example.invalid/dashboard"
  }
  lab_id                  = "test-interconnect"
  aws_region              = "us-east-1"
  aws_expected_account_id = "123456789012"
  oci_region              = "us-ashburn-1"
  oci_tenancy_ocid        = "ocid1.tenancy.oc1..test"
  oci_compartment_ocid    = "ocid1.compartment.oc1..test"
  oci_profile             = "TEST"
  oci_auth                = "APIKey"
  ssh_public_key          = "ssh-ed25519 AAAATEST"
  availability_domain     = "test:US-ASHBURN-AD-1"
  oci_image_id            = "ocid1.image.oc1.iad.test"
  oci_ocpus               = 1
  oci_memory_gbs          = 4
  aws_ami_id              = "ami-0123456789abcdef0"
  aws_instance_type       = "c7i.large"
  pairs                   = [{ aws_ip = "10.44.1.50", oci_ip = "10.55.1.50" }]
  network = {
    interconnect_ready          = true
    aws_vpc_id                  = "vpc-0123456789abcdef0"
    aws_endpoint_subnet_id      = "subnet-0123456789abcdef0"
    aws_endpoint_route_table_id = "rtb-0123456789abcdef0"
    aws_interconnect_id         = "mcc-test"
    oci_vcn_id                  = "ocid1.vcn.oc1.iad.test"
    oci_probe_subnet_id         = "ocid1.subnet.oc1.iad.test"
  }
}
run "private_single_pair" {
  command = plan
  assert {
    condition     = aws_instance.receiver[0].private_ip == "10.44.1.50" && !aws_instance.receiver[0].associate_public_ip_address
    error_message = "The receiver must retain its paired private IP without a public address."
  }
  assert {
    condition     = aws_instance.receiver[0].metadata_options[0].http_tokens == "required" && alltrue([for disk in aws_instance.receiver[0].root_block_device : disk.encrypted && disk.delete_on_termination])
    error_message = "Receiver must require IMDSv2 and clean up its encrypted disk."
  }
  assert {
    condition     = aws_vpc_security_group_ingress_rule.iperf[0].cidr_ipv4 == "10.55.1.50/32" && aws_vpc_security_group_ingress_rule.iperf[0].from_port == 5201
    error_message = "The iperf listener must be restricted to the paired OCI client."
  }
}
run "rtt_private_rules" {
  command = plan
  assert {
    condition     = aws_vpc_security_group_ingress_rule.rtt[0].cidr_ipv4 == "10.55.1.50/32" && aws_vpc_security_group_egress_rule.rtt[0].cidr_ipv4 == "10.55.1.50/32" && aws_vpc_security_group_ingress_rule.rtt[0].ip_protocol == "icmp" && aws_vpc_security_group_ingress_rule.rtt[0].from_port == 8 && aws_vpc_security_group_ingress_rule.rtt[0].to_port == 0 && aws_vpc_security_group_egress_rule.rtt[0].ip_protocol == "icmp" && aws_vpc_security_group_egress_rule.rtt[0].from_port == 8 && aws_vpc_security_group_egress_rule.rtt[0].to_port == 0
    error_message = "AWS RTT must permit only echo requests to/from the paired private /32."
  }
  assert {
    condition     = oci_core_network_security_group_security_rule.rtt[0].source == "10.44.1.50/32" && oci_core_network_security_group_security_rule.rtt[0].protocol == "1" && oci_core_network_security_group_security_rule.rtt[0].direction == "INGRESS" && !oci_core_network_security_group_security_rule.rtt[0].stateless && one(oci_core_network_security_group_security_rule.rtt[0].icmp_options).type == 8 && one(oci_core_network_security_group_security_rule.rtt[0].icmp_options).code == 0
    error_message = "OCI RTT must permit only stateful echo requests from the paired AWS private /32."
  }
}
run "independent_second_pair" {
  command = plan
  variables {
    pairs = [{ aws_ip = "10.44.1.50", oci_ip = "10.55.1.50" }, { aws_ip = "10.44.1.51", oci_ip = "10.55.1.51" }]
  }
  assert {
    condition     = length(aws_instance.receiver) == 2 && length(oci_core_instance.client) == 2 && aws_instance.receiver[1].private_ip == "10.44.1.51"
    error_message = "Adding pairs must produce matching independent VM endpoints."
  }
}
