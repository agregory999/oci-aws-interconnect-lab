variable "lab_id" {
  type = string
}

variable "aws_region" {
  type = string
}

variable "aws_expected_account_id" {
  type = string
}

variable "oci_region" {
  type = string
}

variable "oci_tenancy_ocid" {
  type = string
}

variable "oci_profile" {
  type = string
}

variable "oci_auth" {
  type = string
}

variable "oci_compartment_ocid" {
  type = string
}

variable "admin_source_cidr" {
  type = string
}

variable "function_name" {
  type = string
}

variable "lambda_role_arn" {
  type = string
}

variable "test_role_arn" {
  type = string
}

variable "flow_log_role_arn" {
  type = string
}

variable "availability_domain" {
  type = string
}

variable "image_ocid" {
  type = string
}

variable "probe_shape" {
  type = string
}

variable "ssh_public_key" {
  type = string
}

variable "log_retention_days" {
  type = number
}

variable "lambda_memory_mb" {
  type = number
}

variable "lambda_timeout_seconds" {
  type = number
}

variable "lambda_concurrency" {
  type = number
}

variable "probe_ocpus" {
  type = number
}

variable "probe_memory_gbs" {
  type = number
}

variable "network" {
  type = any
}
