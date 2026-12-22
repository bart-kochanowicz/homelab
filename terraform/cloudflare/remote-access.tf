# Home Assistant for enrolled devices on the internet. Enrolment, revocation and the
# emergency stop: docs/security-runbook.md#home-assistant-remote-access.
module "home_assistant_remote_access" {
  source = "../modules/cloudflare/remote-access"

  account_id = var.cloudflare_account_id
  zone_id    = one(data.cloudflare_zones.cavespace.result).id

  tunnel_name        = "homelab-home-assistant"
  hostname           = "ha-remote.thecavespace.net"
  origin             = "https://home-assistant.home-assistant.svc.cluster.local:8123"
  origin_server_name = "ha.thecavespace.net"

  # Signing requests are public; private keys stay out of the repository.
  client_certificates = {
    iphone-bart = {
      csr           = file("${path.module}/client-certificates/iphone-bart.csr")
      validity_days = 1095
    }
  }
}
