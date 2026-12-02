terraform {
  required_version = ">= 1.7.5, < 2.0.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 6.74.0"
    }
    awscc = {
      source  = "hashicorp/awscc"
      version = "= 1.111.0"
    }
    oci = {
      source  = "oracle/oci"
      version = "= 9.15.0"
    }
  }
}
