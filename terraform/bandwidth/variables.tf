variable "lab_id" { type = string }
variable "aws_region" { type = string }
variable "aws_expected_account_id" { type = string }
variable "oci_region" { type = string }
variable "oci_tenancy_ocid" { type = string }
variable "oci_compartment_ocid" { type = string }
variable "oci_profile" { type = string }
variable "oci_auth" { type = string }
variable "network" { type = any }
variable "ssh_public_key" { type = string }
variable "availability_domain" { type = string }
variable "oci_image_id" { type = string }
variable "oci_ocpus" { type = number }
variable "oci_memory_gbs" { type = number }
variable "aws_ami_id" { type = string }
variable "aws_instance_type" { type = string }
variable "pairs" { type = list(object({ aws_ip = string, oci_ip = string })) }

variable "monitoring" { type = any }
