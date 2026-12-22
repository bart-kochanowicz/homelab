variable "account_id" {
  description = "Cloudflare account ID"
  type        = string
  sensitive   = true
}

variable "zone_id" {
  description = "ID of the zone that holds the public name. The certificate and cache rules cover all of its proxied names"
  type        = string
}

variable "hostname" {
  description = "Public name of the application"
  type        = string
}

variable "origin" {
  description = "HTTPS URL of the application inside the cluster"
  type        = string

  validation {
    condition     = startswith(var.origin, "https://")
    error_message = "The tunnel must reach the application over TLS."
  }
}

variable "origin_server_name" {
  description = "Name the application's certificate must be valid for"
  type        = string
}

variable "tunnel_name" {
  description = "Name of the tunnel in the Cloudflare dashboard"
  type        = string
}

variable "client_certificates" {
  description = "Devices that may connect, keyed by name, each with the signing request of its own private key. Empty refuses every device"
  type = map(object({
    csr           = string
    validity_days = number
  }))

  validation {
    condition = alltrue([
      for device in values(var.client_certificates) :
      startswith(device.csr, "-----BEGIN CERTIFICATE REQUEST-----") && !strcontains(device.csr, "PRIVATE KEY")
    ])
    error_message = "Every device needs a PEM signing request, without its private key."
  }

  validation {
    condition     = length(distinct([for device in values(var.client_certificates) : trimspace(device.csr)])) == length(var.client_certificates)
    error_message = "Every device must have its own signing request."
  }
}
