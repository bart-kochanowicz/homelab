data "cloudflare_zones" "cavespace" {
  name = "thecavespace.net"
  account = {
    id = var.cloudflare_account_id
  }

  lifecycle {
    postcondition {
      condition     = length(self.result) == 1
      error_message = "Expected exactly one thecavespace.net zone in the configured Cloudflare account."
    }
  }
}

resource "cloudflare_dns_record" "dmarc" {
  zone_id = one(data.cloudflare_zones.cavespace.result).id
  name    = "_dmarc.thecavespace.net"
  type    = "TXT"
  content = "v=DMARC1; p=none"
  ttl     = 300
  proxied = false
}
