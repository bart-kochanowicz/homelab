mock_provider "cloudflare" {
  mock_resource "cloudflare_zero_trust_tunnel_cloudflared" {
    defaults = { id = "11111111-2222-3333-4444-555555555555" }
  }
  mock_resource "cloudflare_client_certificate" {
    defaults = {
      fingerprint_sha256 = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      certificate        = "certificate"
      expires_on         = "2030-01-01T00:00:00Z"
    }
  }
}

variables {
  # Required by the root, unused by the module under test.
  cloudflare_api_token  = "test"
  cloudflare_account_id = "test"
  heartbeat_recipient   = "operator@example.com"
  heartbeat_token       = "test"

  account_id         = "test-account"
  zone_id            = "0123456789abcdef0123456789abcdef"
  tunnel_name        = "homelab-home-assistant"
  hostname           = "ha-remote.thecavespace.net"
  origin             = "https://home-assistant.home-assistant.svc.cluster.local:8123"
  origin_server_name = "ha.thecavespace.net"
  client_certificates = {
    phone  = { csr = "-----BEGIN CERTIFICATE REQUEST-----\nphone\n-----END CERTIFICATE REQUEST-----\n", validity_days = 1095 }
    tablet = { csr = "-----BEGIN CERTIFICATE REQUEST-----\ntablet\n-----END CERTIFICATE REQUEST-----\n", validity_days = 1095 }
  }
}

run "only_enrolled_unrevoked_certificates_pass" {
  module {
    source = "../modules/cloudflare/remote-access"
  }
  assert {
    condition = (
      cloudflare_ruleset.client_certificate.phase == "http_request_firewall_custom" &&
      cloudflare_ruleset.client_certificate.kind == "zone" &&
      length(cloudflare_ruleset.client_certificate.rules) == 1 &&
      cloudflare_ruleset.client_certificate.rules[0].action == "block" &&
      cloudflare_ruleset.client_certificate.rules[0].enabled
    )
    error_message = "The zone must have exactly one enabled blocking rule and nothing that skips it."
  }
  # The exact expression also proves there is no host, path or method condition.
  assert {
    condition     = cloudflare_ruleset.client_certificate.rules[0].expression == "not (cf.tls_client_auth.cert_verified and not cf.tls_client_auth.cert_revoked and cf.tls_client_auth.cert_fingerprint_sha256 in {\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\" \"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\"})"
    error_message = "The rule must refuse unverified, revoked and unenrolled certificates on every host and path."
  }
}

run "no_enrolled_device_blocks_everything" {
  command = plan
  module {
    source = "../modules/cloudflare/remote-access"
  }
  variables {
    client_certificates = {}
  }
  assert {
    condition     = cloudflare_ruleset.client_certificate.rules[0].expression == "true"
    error_message = "An empty enrolment list must refuse every request."
  }
}

run "tunnel_routes_only_home_assistant_over_verified_tls" {
  command = plan
  module {
    source = "../modules/cloudflare/remote-access"
  }
  assert {
    condition = (
      length(cloudflare_zero_trust_tunnel_cloudflared_config.this.config.ingress) == 2 &&
      cloudflare_zero_trust_tunnel_cloudflared_config.this.config.ingress[0].hostname == "ha-remote.thecavespace.net" &&
      cloudflare_zero_trust_tunnel_cloudflared_config.this.config.ingress[0].service == "https://home-assistant.home-assistant.svc.cluster.local:8123" &&
      cloudflare_zero_trust_tunnel_cloudflared_config.this.config.ingress[0].origin_request.origin_server_name == "ha.thecavespace.net" &&
      cloudflare_zero_trust_tunnel_cloudflared_config.this.config.ingress[0].origin_request.no_tls_verify == false &&
      cloudflare_zero_trust_tunnel_cloudflared_config.this.config.ingress[1].service == "http_status:404"
    )
    error_message = "The tunnel must route one hostname to Home Assistant with TLS verification and answer 404 otherwise."
  }
}

run "one_proxied_name_and_no_edge_cache" {
  module {
    source = "../modules/cloudflare/remote-access"
  }
  assert {
    condition = (
      cloudflare_dns_record.this.name == "ha-remote.thecavespace.net" &&
      cloudflare_dns_record.this.type == "CNAME" &&
      cloudflare_dns_record.this.content == "11111111-2222-3333-4444-555555555555.cfargotunnel.com" &&
      cloudflare_dns_record.this.proxied
    )
    error_message = "The remote name must be a proxied record for the tunnel."
  }
  assert {
    condition = (
      cloudflare_ruleset.cache_bypass.phase == "http_request_cache_settings" &&
      length(cloudflare_ruleset.cache_bypass.rules) == 1 &&
      cloudflare_ruleset.cache_bypass.rules[0].expression == "true" &&
      cloudflare_ruleset.cache_bypass.rules[0].enabled &&
      cloudflare_ruleset.cache_bypass.rules[0].action == "set_cache_settings" &&
      cloudflare_ruleset.cache_bypass.rules[0].action_parameters.cache == false
    )
    error_message = "The edge must not cache any proxied response."
  }
}

run "the_edge_asks_for_certificates_on_the_public_name" {
  module {
    source = "../modules/cloudflare/remote-access"
  }
  assert {
    condition = (
      cloudflare_certificate_authorities_hostname_associations.this.hostnames == toset(["ha-remote.thecavespace.net"]) &&
      cloudflare_certificate_authorities_hostname_associations.this.mtls_certificate_id == null
    )
    error_message = "Cloudflare's own certificate authority must be used for the public name."
  }
}

run "reject_an_unexpected_fingerprint" {
  module {
    source = "../modules/cloudflare/remote-access"
  }
  variables {
    client_certificates = {
      laptop = { csr = "-----BEGIN CERTIFICATE REQUEST-----\nlaptop\n-----END CERTIFICATE REQUEST-----\n", validity_days = 1095 }
    }
  }
  override_resource {
    target = cloudflare_client_certificate.this
    values = { fingerprint_sha256 = "aa\"} or true or cf.x in {\"" }
  }
  expect_failures = [cloudflare_client_certificate.this]
}

run "reject_a_private_key" {
  command = plan
  module {
    source = "../modules/cloudflare/remote-access"
  }
  variables {
    client_certificates = {
      phone = { csr = "-----BEGIN CERTIFICATE REQUEST-----\nphone\n-----BEGIN PRIVATE KEY-----\n", validity_days = 1095 }
    }
  }
  expect_failures = [var.client_certificates]
}

run "reject_a_signing_request_shared_by_two_devices" {
  command = plan
  module {
    source = "../modules/cloudflare/remote-access"
  }
  variables {
    client_certificates = {
      phone  = { csr = "-----BEGIN CERTIFICATE REQUEST-----\nsame\n-----END CERTIFICATE REQUEST-----\n", validity_days = 1095 }
      tablet = { csr = "-----BEGIN CERTIFICATE REQUEST-----\nsame\n-----END CERTIFICATE REQUEST-----", validity_days = 1095 }
    }
  }
  expect_failures = [var.client_certificates]
}

run "reject_a_plaintext_origin" {
  command = plan
  module {
    source = "../modules/cloudflare/remote-access"
  }
  variables {
    origin = "http://home-assistant.home-assistant.svc.cluster.local:8123"
  }
  expect_failures = [var.origin]
}
