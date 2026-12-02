terraform {
  backend "local" {
    path = "../../state/mon/terraform.tfstate"
  }
}
