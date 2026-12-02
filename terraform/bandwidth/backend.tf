terraform {
  backend "local" {
    path = "../../state/bandwidth/terraform.tfstate"
  }
}
