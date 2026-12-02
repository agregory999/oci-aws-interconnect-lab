terraform {
  backend "local" {
    path = "../../state/infra/terraform.tfstate"
  }
}
