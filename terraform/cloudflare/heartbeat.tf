module "heartbeat" {
  source = "../modules/cloudflare/heartbeat"

  account_id = var.cloudflare_account_id
  zone_id    = one(data.cloudflare_zones.cavespace.result).id

  sending_domain = "thecavespace.net"
  recipient      = var.heartbeat_recipient
  signal_token   = var.heartbeat_token
}
