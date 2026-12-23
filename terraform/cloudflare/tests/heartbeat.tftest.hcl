mock_provider "cloudflare" {
  mock_resource "cloudflare_d1_database" {
    defaults = { id = "11111111-2222-3333-4444-555555555555" }
  }
}

variables {
  # Required by the root, unused by the module under test.
  cloudflare_api_token  = "test"
  cloudflare_account_id = "test"
  heartbeat_recipient   = "operator@example.com"
  heartbeat_token       = "test-token-test-token-test-token"

  account_id     = "test-account"
  zone_id        = "0123456789abcdef0123456789abcdef"
  sending_domain = "example.com"
  recipient      = "operator@example.com"
  signal_token   = "test-token-test-token-test-token"
}

run "worker_reaches_only_its_database_and_the_recipient" {
  module {
    source = "../modules/cloudflare/heartbeat"
  }
  # The Worker reads these names. Another binding needs a change here.
  assert {
    condition = {
      for binding in cloudflare_workers_script.this.bindings : binding.name => binding.type
      } == {
      ALARM_RECIPIENT = "secret_text"
      ALARM_SENDER    = "plain_text"
      DB              = "d1"
      EMAIL           = "send_email"
      SIGNAL_TOKEN    = "secret_text"
    }
    error_message = "The Worker must have only its database, email and secrets."
  }
  assert {
    condition = alltrue([
      for binding in cloudflare_workers_script.this.bindings :
      binding.destination_address == "operator@example.com" && binding.allowed_sender_addresses == tolist(["alarm@example.com"])
      if binding.type == "send_email"
    ])
    error_message = "The Worker must send only from the alarm address to the recipient."
  }
  assert {
    condition = one([
      for binding in cloudflare_workers_script.this.bindings : binding.database_id if binding.name == "DB"
    ]) == "11111111-2222-3333-4444-555555555555"
    error_message = "The Worker must use its own database."
  }
  assert {
    condition     = !cloudflare_workers_script.this.observability.logs.invocation_logs
    error_message = "Logs must not contain request details."
  }
}

run "silence_is_checked_every_minute" {
  command = plan
  module {
    source = "../modules/cloudflare/heartbeat"
  }
  assert {
    condition     = [for schedule in cloudflare_workers_cron_trigger.this.schedules : schedule.cron] == ["* * * * *"]
    error_message = "The silence check must run every minute."
  }
  assert {
    condition = (
      cloudflare_workers_script_subdomain.this.enabled &&
      !cloudflare_workers_script_subdomain.this.previews_enabled
    )
    error_message = "Only the deployed Worker may have a public address."
  }
}

run "undeliverable_alarms_fail" {
  command = plan
  module {
    source = "../modules/cloudflare/heartbeat"
  }
  assert {
    condition     = !cloudflare_email_sending_subdomain.this.drop_suppressed_recipients
    error_message = "An email to a suppressed recipient must fail instead of being dropped."
  }
}

run "short_token_is_refused" {
  command = plan
  module {
    source = "../modules/cloudflare/heartbeat"
  }
  variables {
    signal_token = "short"
  }
  expect_failures = [var.signal_token]
}

run "missing_recipient_is_refused" {
  command = plan
  module {
    source = "../modules/cloudflare/heartbeat"
  }
  variables {
    recipient = ""
  }
  expect_failures = [var.recipient]
}
