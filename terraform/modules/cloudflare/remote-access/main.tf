# The owner reads the token in the dashboard and seals it. Do not read it here: a data
# source would store it in the state.
resource "cloudflare_zero_trust_tunnel_cloudflared" "this" {
  account_id = var.account_id
  name       = var.tunnel_name
  config_src = "cloudflare"
}

# Destroying a certificate revokes it.
resource "cloudflare_client_certificate" "this" {
  for_each = var.client_certificates

  zone_id       = var.zone_id
  csr           = each.value.csr
  validity_days = each.value.validity_days

  lifecycle {
    postcondition {
      condition     = can(regex("^[0-9a-f]{64}$", self.fingerprint_sha256))
      error_message = "Cloudflare returned an unexpected fingerprint; the certificate rule needs 64 lowercase hexadecimal digits."
    }
  }
}

# The edge asks for a client certificate only on these names. Without this, the rule below
# refuses everyone.
resource "cloudflare_certificate_authorities_hostname_associations" "this" {
  zone_id   = var.zone_id
  hostnames = [var.hostname]
}

locals {
  # cert_verified stays true for a revoked certificate, so revocation is a separate
  # check. An empty set is not a valid expression: without devices, block everything.
  client_certificate_rejected = length(var.client_certificates) == 0 ? "true" : join(" ", [
    "not (cf.tls_client_auth.cert_verified",
    "and not cf.tls_client_auth.cert_revoked",
    "and cf.tls_client_auth.cert_fingerprint_sha256 in {${join(" ", [
      for certificate in cloudflare_client_certificate.this : "\"${certificate.fingerprint_sha256}\""
    ])}})",
  ])
}

# The rule has no host condition: http.host is the raw Host header and may carry a port,
# so comparing it could be bypassed. It covers every proxied name in the zone; the email
# records are DNS-only and never pass through it.
resource "cloudflare_ruleset" "client_certificate" {
  zone_id     = var.zone_id
  name        = "Client certificate"
  description = "Refuse proxied requests without an enrolled client certificate"
  kind        = "zone"
  phase       = "http_request_firewall_custom"
  rules = [{
    ref         = "require_enrolled_client_certificate"
    description = "Block requests without an enrolled client certificate"
    expression  = local.client_certificate_rejected
    action      = "block"
    enabled     = true
  }]
}

resource "cloudflare_ruleset" "cache_bypass" {
  zone_id     = var.zone_id
  name        = "Cache bypass"
  description = "Keep private responses out of the edge cache"
  kind        = "zone"
  phase       = "http_request_cache_settings"
  rules = [{
    ref               = "bypass_cache"
    description       = "Never cache proxied responses"
    expression        = "true"
    action            = "set_cache_settings"
    action_parameters = { cache = false }
    enabled           = true
  }]
}
