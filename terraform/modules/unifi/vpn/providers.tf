terraform {
  required_version = ">= 1.17.3"

  required_providers {
    unifi = {
      source  = "ubiquiti-community/unifi"
      version = "0.70.2"
    }
    wireguard = {
      source  = "OJFord/wireguard"
      version = "0.5.0"
    }
  }
}
