# Only declared attributes that differ are sent. UniFi also replaces its legacy
# x_api_token on every mgmt write. Destroying this resource only removes it from state.
resource "unifi_setting" "site" {
  site = var.controller.site

  mgmt = {
    # A firmware update restarts the switches and cuts both cluster nodes off.
    auto_upgrade = { enabled = false }
  }
}
