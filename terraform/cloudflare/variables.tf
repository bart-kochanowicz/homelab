variable "cloudflare_api_token" {
  description = "Cloudflare API token with R2 Storage Write and Cloudflare Tunnel Write for the account, and Zone Read, DNS Write, Zone WAF Write, Cache Rules Write and SSL and Certificates Write for thecavespace.net"
  type        = string
  sensitive   = true
}

variable "cloudflare_account_id" {
  description = "Cloudflare account ID"
  type        = string
  sensitive   = true
}
