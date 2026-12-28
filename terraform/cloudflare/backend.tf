terraform {
  required_version = "~> 1.17.3"

  backend "s3" {
    key = "prod/homelab/terraform.tfstate"
  }
}
