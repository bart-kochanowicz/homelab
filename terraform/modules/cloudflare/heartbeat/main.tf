# Emails the operator when the homelab's alerting goes silent. The Worker has no
# route or hostname in the zone: Alertmanager calls its workers.dev address.
locals {
  name   = "homelab-heartbeat"
  sender = "alarm@${var.sending_domain}"
}

# Cloudflare creates and locks the MX, SPF and DKIM records under cf-bounce.
resource "cloudflare_email_sending_subdomain" "this" {
  zone_id = var.zone_id
  name    = var.sending_domain

  # Dropping would report an alarm as sent although nobody receives it.
  drop_suppressed_recipients = false
  preview_enabled            = false
}

resource "cloudflare_email_routing_address" "recipient" {
  account_id = var.account_id
  email      = var.recipient
}

# Holds one row with the latest signal and alarm times. The Worker creates it.
resource "cloudflare_d1_database" "this" {
  account_id = var.account_id
  name       = local.name

  # Checks must read the latest signal, not a delayed copy.
  read_replication = {
    mode = "disabled"
  }
}

resource "cloudflare_workers_script" "this" {
  account_id         = var.account_id
  script_name        = local.name
  content_file       = "${path.module}/worker.mjs"
  content_sha256     = filesha256("${path.module}/worker.mjs")
  main_module        = "worker.mjs"
  compatibility_date = "2026-12-01"

  bindings = [
    {
      name = "ALARM_RECIPIENT"
      type = "secret_text"
      text = var.recipient
    },
    {
      name = "ALARM_SENDER"
      type = "plain_text"
      text = local.sender
    },
    {
      name        = "DB"
      type        = "d1"
      database_id = cloudflare_d1_database.this.id
    },
    {
      name                     = "EMAIL"
      type                     = "send_email"
      destination_address      = var.recipient
      allowed_sender_addresses = [local.sender]
    },
    {
      name = "SIGNAL_TOKEN"
      type = "secret_text"
      text = var.signal_token
    },
  ]

  # Keeps the Worker's own messages. Invocation logs would add request details.
  observability = {
    enabled = true
    logs = {
      enabled         = true
      invocation_logs = false
    }
  }
}

resource "cloudflare_workers_cron_trigger" "this" {
  account_id  = var.account_id
  script_name = cloudflare_workers_script.this.script_name

  schedules = [{ cron = "* * * * *" }]
}

resource "cloudflare_workers_script_subdomain" "this" {
  account_id       = var.account_id
  script_name      = cloudflare_workers_script.this.script_name
  enabled          = true
  previews_enabled = false
}
