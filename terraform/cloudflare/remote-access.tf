# A tunnel without routes and the certificate check for proxied names. Nothing is published.
module "home_assistant_remote_access" {
  source = "../modules/cloudflare/remote-access"

  account_id = var.cloudflare_account_id
  zone_id    = one(data.cloudflare_zones.cavespace.result).id

  tunnel_name = "homelab-home-assistant"
  hostname    = "ha-remote.thecavespace.net"

  # Signing requests are public; private keys stay out of the repository.
  client_certificates = {
    iphone-bart = {
      csr           = file("${path.module}/client-certificates/iphone-bart.csr")
      validity_days = 1095
    }
  }
}
