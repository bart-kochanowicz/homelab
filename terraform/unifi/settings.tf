# Only the declared attributes are sent; the rest of the site settings stay as they
# are in UniFi. Destroying this resource only removes it from state.
resource "unifi_setting" "site" {
  site = var.controller.site

  mgmt = {
    # A firmware update restarts the switches and cuts both cluster nodes off.
    auto_upgrade = { enabled = false }
  }
}
