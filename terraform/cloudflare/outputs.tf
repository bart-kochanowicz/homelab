output "terraform_state_backup_bucket" {
  description = "Private Cloudflare R2 bucket for off-site Terraform state snapshots"
  value       = module.cloudflare.terraform_state_backup_bucket
}

output "remote_access_certificates" {
  description = "Public client certificates to import into enrolled devices, with their expiry"
  value       = module.home_assistant_remote_access.client_certificates
}
