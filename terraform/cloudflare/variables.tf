variable "cloudflare_api_token" {
  description = "Cloudflare API token with R2 Storage Write, Cloudflare Tunnel Write, Workers Scripts Write, D1 Write, Email Sending Write and Email Routing Addresses Write for the account, and Zone Read, DNS Write, Zone WAF Write, Cache Rules Write and SSL and Certificates Write for thecavespace.net"
  type        = string
  sensitive   = true
}

variable "cloudflare_account_id" {
  description = "Cloudflare account ID"
  type        = string
  sensitive   = true
}

variable "heartbeat_recipient" {
  description = "Email address that receives the alarm when the homelab goes silent"
  type        = string
  sensitive   = true
}

variable "heartbeat_token" {
  description = "Secret that Alertmanager sends with every signal to the heartbeat Worker"
  type        = string
  sensitive   = true
}
