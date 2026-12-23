variable "account_id" {
  description = "Cloudflare account ID"
  type        = string
  sensitive   = true
}

variable "zone_id" {
  description = "ID of the zone that holds the sending domain"
  type        = string
}

variable "sending_domain" {
  description = "Domain that Cloudflare may send the alarm emails from"
  type        = string
}

variable "recipient" {
  description = "Address that receives the alarm. Cloudflare delivers only after its owner opens the confirmation link"
  type        = string
  sensitive   = true

  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+$", var.recipient))
    error_message = "The recipient must be one email address."
  }
}

variable "signal_token" {
  description = "Secret that Alertmanager sends with every signal"
  type        = string
  sensitive   = true

  # The Worker refuses every signal when its token is shorter.
  validation {
    condition     = can(regex("^[A-Za-z0-9_-]{32,}$", var.signal_token))
    error_message = "The token must have at least 32 letters, digits, hyphens or underscores."
  }
}
