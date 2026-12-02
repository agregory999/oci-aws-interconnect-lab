data "aws_caller_identity" "operator" {}

data "aws_availability_zones" "available" {
  state = "available"
}

resource "aws_vpc" "lab" {
  cidr_block           = var.aws_vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = "${var.lab_id}-vpc" }
}

resource "aws_subnet" "endpoint" {
  vpc_id                  = aws_vpc.lab.id
  cidr_block              = var.aws_endpoint_subnet_cidr
  availability_zone       = sort(data.aws_availability_zones.available.names)[0]
  map_public_ip_on_launch = false
  tags                    = { Name = "${var.lab_id}-endpoint" }
}

resource "aws_route_table" "endpoint" {
  vpc_id = aws_vpc.lab.id
  tags   = { Name = "${var.lab_id}-endpoint" }
}

resource "aws_route_table_association" "endpoint" {
  subnet_id      = aws_subnet.endpoint.id
  route_table_id = aws_route_table.endpoint.id
}

resource "aws_vpn_gateway" "lab" {
  amazon_side_asn = "64512"
  tags            = { Name = "${var.lab_id}-vgw" }
}

resource "aws_vpn_gateway_attachment" "lab" {
  vpc_id         = aws_vpc.lab.id
  vpn_gateway_id = aws_vpn_gateway.lab.id
}

resource "aws_route" "to_oci" {
  route_table_id         = aws_route_table.endpoint.id
  destination_cidr_block = var.oci_vcn_cidr
  gateway_id             = aws_vpn_gateway.lab.id
  depends_on             = [aws_vpn_gateway_attachment.lab]
}

resource "aws_dx_gateway" "lab" {
  name            = "${var.lab_id}-dxgw"
  amazon_side_asn = "64512"
}

resource "aws_dx_gateway_association" "lab" {
  dx_gateway_id         = aws_dx_gateway.lab.id
  associated_gateway_id = aws_vpn_gateway.lab.id
  allowed_prefixes      = [var.aws_vpc_cidr]
  depends_on            = [aws_vpn_gateway_attachment.lab]
}
