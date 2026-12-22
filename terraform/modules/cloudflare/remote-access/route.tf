resource "cloudflare_zero_trust_tunnel_cloudflared_config" "this" {
  account_id = var.account_id
  tunnel_id  = cloudflare_zero_trust_tunnel_cloudflared.this.id
  source     = "cloudflare"
  config = {
    ingress = [
      {
        hostname = var.hostname
        service  = var.origin
        origin_request = {
          origin_server_name = var.origin_server_name
          no_tls_verify      = false
        }
      },
      { service = "http_status:404" },
    ]
  }
}

resource "cloudflare_dns_record" "this" {
  zone_id = var.zone_id
  name    = var.hostname
  type    = "CNAME"
  content = "${cloudflare_zero_trust_tunnel_cloudflared.this.id}.cfargotunnel.com"
  ttl     = 1
  proxied = true

  # The name must not exist before the rules that protect it, nor outlive them.
  depends_on = [
    cloudflare_ruleset.client_certificate,
    cloudflare_ruleset.cache_bypass,
    cloudflare_zero_trust_tunnel_cloudflared_config.this,
  ]
}
