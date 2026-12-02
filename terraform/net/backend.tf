terraform {
  backend "local" {
    path = "../../state/net/terraform.tfstate"
  }
}
