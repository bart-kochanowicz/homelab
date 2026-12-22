output "client_certificates" {
  description = "Public certificate and expiry of each device. The private keys never leave the owner's Mac"
  value = {
    for device, certificate in cloudflare_client_certificate.this : device => {
      certificate = certificate.certificate
      expires_on  = certificate.expires_on
    }
  }
}
