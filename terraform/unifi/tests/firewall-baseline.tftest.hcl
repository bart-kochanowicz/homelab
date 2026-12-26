mock_provider "unifi" {}

override_data {
  target = data.unifi_network.default
  values = { id = "test-default-lan", purpose = "corporate", subnet = "192.168.1.1/24" }
}

override_module {
  target = module.networks
  outputs = {
    network_ids = {
      endeavour       = "test-work"
      orbit           = "test-home"
      stardust        = "test-iot"
      launchpad       = "test-servers"
      apollo          = "test-admin"
      mission-control = "test-management"
      parking         = "test-parking"
    }
  }
}

override_resource {
  target = module.reservations.unifi_client.this["houston-01"]
  values = { id = "02:00:00:00:00:10", mac = "02:00:00:00:00:10" }
}

override_resource {
  target = module.reservations.unifi_client.this["control-plane-01"]
  values = { id = "02:00:00:00:00:11", mac = "02:00:00:00:00:11" }
}

override_resource {
  target = module.reservations.unifi_client.this["worker-01"]
  values = { id = "02:00:00:00:00:12", mac = "02:00:00:00:00:12" }
}

override_resource {
  target = module.reservations.unifi_client.this["windowspc-01"]
  values = { id = "02:00:00:00:00:80", mac = "02:00:00:00:00:80" }
}

override_resource {
  target = module.reservations.unifi_client.this["tv-ambient"]
  values = { id = "02:00:00:00:00:50", mac = "02:00:00:00:00:50" }
}

override_resource {
  target = module.reservations.unifi_client.this["front-door-camera"]
  values = { id = "02:00:00:00:00:51", mac = "02:00:00:00:00:51" }
}

override_resource {
  target = module.reservations.unifi_client.this["sonoff-zigbee"]
  values = { id = "02:00:00:00:00:52", mac = "02:00:00:00:00:52" }
}

override_resource {
  target = module.reservations.unifi_client.this["lg-tv"]
  values = { id = "02:00:00:00:00:40", mac = "02:00:00:00:00:40" }
}

override_resource {
  target = module.reservations.unifi_client.this["moonlightos"]
  values = { id = "02:00:00:00:00:41", mac = "02:00:00:00:00:41" }
}

override_resource {
  target = module.reservations.unifi_client.this["office-light"]
  values = { id = "02:00:00:00:00:53", mac = "02:00:00:00:00:53" }
}

override_resource {
  target = module.devices.unifi_device.this["switch-desk"]
  values = { id = "02:00:00:00:00:05", mac = "02:00:00:00:00:05" }
}

override_resource {
  target = module.devices.unifi_device.this["switch-rack"]
  values = { id = "02:00:00:00:00:07", mac = "02:00:00:00:00:07" }
}

override_resource {
  target = module.devices.unifi_device.this["voyager-01"]
  values = { id = "02:00:00:00:00:06", mac = "02:00:00:00:00:06" }
}

override_module {
  target = module.port_profiles
  outputs = {
    port_profile_ids = { access-apollo = "test-admin-profile", access-orbit = "test-home-profile", access-stardust = "test-iot-profile", access-launchpad = "test-servers-profile", access-parking = "test-parking-profile", switch-trunk = "test-trunk-profile", ap = "test-ap-profile" }
  }
}

override_module {
  target = module.vpn
  outputs = {
    network_id        = "test-vpn"
    server_public_key = "test-server-public-key"
    endpoint          = "198.51.100.10:51820"
  }
}

variables {
  infrastructure_macs = {
    switch-desk       = "02:00:00:00:00:05"
    switch-rack       = "02:00:00:00:00:07"
    voyager-01        = "02:00:00:00:00:06"
    houston-01        = "02:00:00:00:00:10"
    control-plane-01  = "02:00:00:00:00:11"
    worker-01         = "02:00:00:00:00:12"
    front-door-camera = "02:00:00:00:00:51"
    lg-tv             = "02:00:00:00:00:40"
    moonlightos       = "02:00:00:00:00:41"
    office-light      = "02:00:00:00:00:53"
    sonoff-zigbee     = "02:00:00:00:00:52"
    tv-ambient        = "02:00:00:00:00:50"
    windowspc-01      = "02:00:00:00:00:80"
  }
  vpn_public_ip = "198.51.100.10"
  vpn_peer_public_keys = {
    macbook-01   = "hSDwCYkwp1R0i33ctD73Wg2/Og0mOBr066SpjqqbTmo="
    iphone-01    = "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBA="
    windowspc-01 = "CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCA="
    ipad-01      = "DDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDA="
  }
  controller = { url = "https://unifi.example.internal" }
  unifi_auth = { username = "test-only", password = "test-only" } # gitleaks:allow -- mock provider input
  wifi_passphrases = {
    apollo    = "test-only-passphrase"
    endeavour = "test-work-passphrase"
    orbit     = "test-home-passphrase"
    stardust  = "test-iot-passphrase"
  }
}

run "only_active_lans_have_profiles_and_firewall_zones" {
  command = plan

  assert {
    condition = (
      toset(keys(local.vlan_ids)) == toset(["endeavour", "orbit", "stardust", "launchpad", "apollo", "mission-control"]) &&
      !contains(keys(local.port_profiles), "access-comet") &&
      !contains(local.port_profiles.ap.tagged_networks, "comet") &&
      toset(keys(module.firewall.zone_ids)) == toset(keys(local.vlan_ids)) &&
      alltrue([for rule in values(local.firewall_rules) :
        rule.source.zone != "comet" && rule.destination.zone != "comet"
      ])
    )
    error_message = "Only active LANs may have access profiles, AP tags and firewall zones or rules."
  }
}

run "sonoff_uses_only_switch_rack_port2_in_iot" {
  command = plan

  assert {
    condition = (
      flatten([for key, device in local.devices : [for port in values(device.ports) :
        "${key}/${port.index}" if port.profile == "access-stardust"
      ]]) == ["switch-rack/2"] &&
      local.port_profiles["access-stardust"].native_network == "stardust"
    )
    error_message = "Only switch-rack port 2 must use the SONOFF IoT access profile."
  }
}

run "least_privilege_access_matrix" {
  command = plan

  assert {
    condition = alltrue([
      for name, rule in local.firewall_rules :
      !contains(["endeavour", "stardust"], rule.source.zone) ? true : (
        name == "camera-mqtt" ? (
          rule.source.zone == "stardust" &&
          rule.source.ips == ["10.0.50.190"] &&
          rule.protocol == "tcp" &&
          rule.ip_version == "IPV4" &&
          rule.destination.zone == "launchpad" &&
          rule.destination.ips == ["10.0.70.202"] &&
          rule.destination.ports == "1883,7967"
          ) : (
          rule.destination.zone == "external" ? try(rule.destination.invert_ips, false) :
          rule.destination.zone == "gateway" && (
            try(rule.destination.ports == "53", false) ||
            (try(rule.protocol == "udp", false) && try(contains(["67", "123"], rule.destination.ports), false)) ||
            try(rule.protocol == "icmpv6", false)
          )
        )
      )
    ])
    error_message = "Work and IoT may reach only public Internet and required gateway services; the one exception is the camera publishing MQTT to its broker VIP."
  }
  assert {
    condition = (
      alltrue([for rule in values(local.firewall_rules) :
        rule.source.zone != "apollo" || !contains(["endeavour", "orbit", "stardust"], rule.destination.zone) ||
        (try(rule.protocol == "tcp" && rule.ip_version == "IPV4", false) && (
          (rule.destination.zone == "stardust" && try(
            rule.destination.ips == [local.dhcp_reservations["sonoff-zigbee"].ip] &&
            rule.destination.ports == "80", false
            )) || (rule.destination.zone == "stardust" && try(
            rule.destination.ips == [local.dhcp_reservations["front-door-camera"].ip] &&
            rule.destination.ports == "22", false
            )) || (rule.destination.zone == "orbit" && try(
            rule.destination.ips == [local.dhcp_reservations["lg-tv"].ip] &&
            rule.destination.ports == "9922,9991", false
            )) || (rule.destination.zone == "orbit" && try(
            rule.destination.ips == [local.dhcp_reservations["moonlightos"].ip] &&
            rule.destination.ports == "22", false
          ))
        ))
      ]) &&
      local.firewall_rules.admin-servers.destination.zone == "launchpad" &&
      local.firewall_rules.admin-management.destination.zone == "mission-control" &&
      local.firewall_rules.admin-gateway.destination.zone == "gateway"
    )
    error_message = "Admin may reach only the exact SONOFF console, camera SSH, LG Developer Mode and Moonlight client SSH ports in client networks."
  }
  assert {
    condition = alltrue([
      for name, rule in local.firewall_rules :
      rule.source.zone != "orbit" || !contains(["internal", "launchpad"], rule.destination.zone) ? true : (
        rule.protocol == "tcp" && (
          name == "home-ha-https" ? (
            rule.ip_version == "IPV4" && rule.destination.ports == "443" &&
            rule.destination.zone == "launchpad" && rule.destination.ips == ["10.0.70.200"]
          ) : contains(["8123", "30000"], rule.destination.ports) && length(rule.destination.clients) == 1
        )
      )
    ])
    error_message = "Home server access must identify a registered server or the exact HA HTTPS VIP."
  }
  assert {
    condition = (
      contains(local.non_public_destinations, "192.168.0.0/16") &&
      contains(local.non_public_destinations, "fc00::/7") &&
      contains(local.non_public_destinations, "fe80::/10") &&
      local.firewall_rules.admin-ont.source.zone == "apollo" &&
      local.firewall_rules.admin-ont.destination.ips == ["192.168.100.1"] &&
      local.firewall_rules["houston-01-controller"].source.clients == [local.server_macs["houston-01"]] &&
      local.firewall_rules["houston-01-controller"].destination.ports == "443"
    )
    error_message = "Internet rules must exclude private/ONT destinations and controller access must identify Houston."
  }
}

run "admin_home_access_is_limited_to_the_tv_and_moonlight_client" {
  command = plan

  assert {
    condition = (
      toset([for name, rule in local.firewall_rules : name
        if rule.source.zone == "apollo" && rule.destination.zone == "orbit"
      ]) == toset(["admin-lg-devmode", "admin-moonlightos-ssh"]) &&
      local.firewall_rules.admin-lg-devmode.destination.ips == ["10.0.40.107"] &&
      local.firewall_rules.admin-lg-devmode.destination.ports == "9922,9991" &&
      local.firewall_rules.admin-lg-devmode.protocol == "tcp" &&
      local.firewall_rules.admin-lg-devmode.ip_version == "IPV4" &&
      try(local.firewall_rules.admin-lg-devmode.reply, true) &&
      try(local.firewall_rules.admin-lg-devmode.track_state, true) &&
      !try(local.firewall_rules.admin-lg-devmode.source.invert_ips, false) &&
      !try(local.firewall_rules.admin-lg-devmode.destination.invert_ips, false)
    )
    error_message = "Admin may reach Home only through LG Developer Mode on the TV and SSH on the Moonlight client; the TV rule must allow only SSH and Key Server, with stateful replies."
  }
}

run "admin_reaches_the_moonlight_client_only_over_ssh" {
  command = plan

  assert {
    condition = (
      local.dhcp_reservations["moonlightos"].network == "orbit" &&
      local.dhcp_reservations["moonlightos"].ip == "10.0.40.119" &&
      local.dhcp_reservations["moonlightos"].allow_dynamic_pool &&
      local.private_dns_records["moonlightos"].name == "moonlightos.thecavespace.net" &&
      local.private_dns_records["moonlightos"].address == local.dhcp_reservations["moonlightos"].ip &&
      toset([for name, rule in local.firewall_rules : name
        if contains(try(rule.source.ips, []), "10.0.40.119") || contains(try(rule.destination.ips, []), "10.0.40.119")
      ]) == toset(["admin-moonlightos-ssh", "vpn-moonlightos-ssh"]) &&
      local.firewall_rules.admin-moonlightos-ssh.source == { zone = "apollo" } &&
      local.firewall_rules.admin-moonlightos-ssh.destination == { zone = "orbit", ips = ["10.0.40.119"], ports = "22" } &&
      local.firewall_rules.admin-moonlightos-ssh.protocol == "tcp" &&
      local.firewall_rules.admin-moonlightos-ssh.ip_version == "IPV4" &&
      try(local.firewall_rules.admin-moonlightos-ssh.reply, true) &&
      try(local.firewall_rules.admin-moonlightos-ssh.track_state, true)
    )
    error_message = "Only Admin and the macbook-01 VPN rule may name the reserved Moonlight client in Home; Admin may initiate only TCP 22, with stateful replies."
  }
}

run "empty_address_lists_never_widen_a_rule" {
  command = plan

  assert {
    condition = alltrue(flatten([for rule in values(local.firewall_rules) : [
      for ips in [try(rule.source.ips, ["any"]), try(rule.destination.ips, ["any"])] : length(ips) > 0
    ]]))
    error_message = "The firewall module matches any address when ips is empty; a rule whose address list can be empty must not exist while it is."
  }
}

run "nothing_initiates_connections_to_vpn_peers" {
  command = plan

  assert {
    condition     = [for name, rule in local.firewall_rules : name if rule.destination.zone == "vpn"] == ["vpn-internet-icmp-errors"]
    error_message = "No network may open connections to WireGuard peers; only replies and related Internet ICMP errors reach them."
  }
}

run "vpn_reaches_home_only_for_moonlight_client_ssh" {
  command = plan

  assert {
    condition = (
      toset([for name, rule in local.firewall_rules : name
        if rule.source.zone == "vpn" && rule.destination.zone == "orbit"
      ]) == toset(["vpn-moonlightos-ssh"]) &&
      local.vpn_firewall_rules.vpn-moonlightos-ssh.source == { zone = "vpn", ips = ["10.0.100.10"] } &&
      local.vpn_firewall_rules.vpn-moonlightos-ssh.destination == { zone = "orbit", ips = ["10.0.40.119"], ports = "22" } &&
      local.vpn_firewall_rules.vpn-moonlightos-ssh.protocol == "tcp" &&
      local.vpn_firewall_rules.vpn-moonlightos-ssh.ip_version == "IPV4" &&
      try(local.vpn_firewall_rules.vpn-moonlightos-ssh.reply, true) &&
      try(local.vpn_firewall_rules.vpn-moonlightos-ssh.track_state, true)
    )
    error_message = "WireGuard may reach Home only from the macbook-01 peer, on TCP 22 of the reserved Moonlight client, with stateful replies."
  }
}

run "home_moonlight_is_limited_to_sunshine_on_one_admin_pc" {
  command = plan

  assert {
    condition = (
      local.dhcp_reservations["windowspc-01"].ip == "10.0.80.127" &&
      local.dhcp_reservations["windowspc-01"].network == "apollo" &&
      local.dhcp_reservations["windowspc-01"].allow_dynamic_pool &&
      local.sunshine_ipv4_address == local.dhcp_reservations["windowspc-01"].ip &&
      toset([for name, rule in local.firewall_rules : name
        if rule.source.zone == "orbit" && rule.destination.zone == "apollo"
      ]) == toset(["home-sunshine-tcp", "home-sunshine-udp"]) &&
      alltrue([for name in ["home-sunshine-tcp", "home-sunshine-udp"] :
        local.firewall_rules[name].ip_version == "IPV4" &&
        local.firewall_rules[name].destination.ips == ["10.0.80.127"] &&
        !try(local.firewall_rules[name].destination.invert_ips, false) &&
        try(local.firewall_rules[name].reply, true) &&
        try(local.firewall_rules[name].track_state, true)
      ]) &&
      local.firewall_rules.home-sunshine-tcp.protocol == "tcp" &&
      local.firewall_rules.home-sunshine-tcp.destination.ports == "47984,47989,48010" &&
      local.firewall_rules.home-sunshine-udp.protocol == "udp" &&
      local.firewall_rules.home-sunshine-udp.destination.ports == "47998-48000"
    )
    error_message = "Home may reach only the Sunshine PC on its streaming ports, with stateful replies and no web UI or discovery access."
  }
}

run "ha_reaches_the_sunshine_pc_only_with_wake_on_lan" {
  command = plan

  assert {
    condition = (
      toset([for name, rule in local.firewall_rules : name
        if rule.source.zone == "launchpad" && rule.destination.zone == "apollo"
      ]) == toset(["ha-windowspc-wol"]) &&
      toset([for name, rule in local.firewall_rules : name
        if contains(try(rule.destination.ips, []), "10.0.80.127")
      ]) == toset(["home-sunshine-tcp", "home-sunshine-udp", "ha-windowspc-wol"]) &&
      local.firewall_rules.ha-windowspc-wol.protocol == "udp" &&
      local.firewall_rules.ha-windowspc-wol.ip_version == "IPV4" &&
      local.firewall_rules.ha-windowspc-wol.reply == false &&
      local.firewall_rules.ha-windowspc-wol.source == { zone = "launchpad", ips = ["10.0.70.12"] } &&
      local.firewall_rules.ha-windowspc-wol.destination == { zone = "apollo", ips = [local.sunshine_ipv4_address], ports = "9" }
    )
    error_message = "Servers may reach Admin only for HA's worker to send Wake-on-LAN (UDP 9) to the reserved Sunshine PC, without a reply rule."
  }
}

run "camera_address_is_stable_with_only_the_mqtt_and_admin_ssh_allowances" {
  command = plan

  assert {
    condition = (
      local.dhcp_reservations["front-door-camera"].network == "stardust" &&
      local.dhcp_reservations["front-door-camera"].ip == "10.0.50.190" &&
      local.dhcp_reservations["front-door-camera"].allow_dynamic_pool &&
      local.private_dns_records["front-door-camera"].name == "front-door-camera.thecavespace.net" &&
      local.private_dns_records["front-door-camera"].address == local.dhcp_reservations["front-door-camera"].ip &&
      toset([for name, rule in local.firewall_rules : name
        if contains(try(rule.source.ips, []), "10.0.50.190") || contains(try(rule.destination.ips, []), "10.0.50.190")
      ]) == toset(["admin-camera-ssh", "camera-mqtt"]) &&
      alltrue([for name, rule in local.firewall_rules :
        contains(["admin-camera-ssh", "camera-mqtt"], name) || (
          !contains(try(rule.source.ips, []), "10.0.50.190") &&
          !contains(try(rule.destination.ips, []), "10.0.50.190") &&
          (rule.destination.zone != "stardust" || rule.source.zone == "gateway" ||
            try(contains(["icmp", "icmpv6"], rule.protocol) && rule.states == ["RELATED"], false) ||
            try(rule.destination.ips == [local.dhcp_reservations["office-light"].ip], false) ||
            try(rule.destination.ips == [local.dhcp_reservations["sonoff-zigbee"].ip], false)
          )
        )
      ])
    )
    error_message = "The camera must retain its reserved IoT address and private DNS; the only rules that name it are the MQTT allowance and the Admin SSH access, and only gateway services, related ICMP errors and exact LED/coordinator allowances may enter IoT."
  }
  assert {
    condition = (
      local.firewall_rules.camera-mqtt.protocol == "tcp" &&
      local.firewall_rules.camera-mqtt.ip_version == "IPV4" &&
      local.firewall_rules.camera-mqtt.source == { zone = "stardust", ips = ["10.0.50.190"] } &&
      local.firewall_rules.camera-mqtt.destination == { zone = "launchpad", ips = ["10.0.70.202"], ports = "1883,7967" } &&
      local.private_dns_records.mosquitto.address == "10.0.70.202"
    )
    error_message = "The camera may reach only TCP 1883 (MQTT) and 7967 (its wake-up relay) on the Mosquitto VIP in Servers, from its reserved address."
  }
  assert {
    condition = (
      local.firewall_rules.admin-camera-ssh.protocol == "tcp" &&
      local.firewall_rules.admin-camera-ssh.ip_version == "IPV4" &&
      local.firewall_rules.admin-camera-ssh.source == { zone = "apollo" } &&
      local.firewall_rules.admin-camera-ssh.destination == { zone = "stardust", ips = ["10.0.50.190"], ports = "22" }
    )
    error_message = "Only Admin may reach the camera, and only on TCP 22 (SSH); its web interface on port 80 stays closed."
  }
}

run "ha_lg_access_is_limited_to_the_reserved_webos_service" {
  command = plan

  assert {
    condition = (
      local.dhcp_reservations["lg-tv"].network == "orbit" &&
      local.dhcp_reservations["lg-tv"].ip == "10.0.40.107" &&
      local.dhcp_reservations["lg-tv"].allow_dynamic_pool &&
      local.private_dns_records["lg-tv"].name == "lg-tv.thecavespace.net" &&
      local.private_dns_records["lg-tv"].address == local.dhcp_reservations["lg-tv"].ip &&
      toset([for name, rule in local.firewall_rules : name
        if rule.source.zone == "launchpad" && rule.destination.zone == "orbit" && try(rule.protocol == "tcp", false)
      ]) == toset(["ha-lg-tv"]) &&
      local.firewall_rules.ha-lg-tv.source.ips == ["10.0.70.12"] &&
      local.firewall_rules.ha-lg-tv.destination.ips == ["10.0.40.107"] &&
      local.firewall_rules.ha-lg-tv.destination.ports == "3000,3001" &&
      local.firewall_rules.ha-lg-tv.ip_version == "IPV4" &&
      try(local.firewall_rules.ha-lg-tv.reply, true) &&
      try(local.firewall_rules.ha-lg-tv.track_state, true) &&
      !try(local.firewall_rules.ha-lg-tv.source.invert_ips, false) &&
      !try(local.firewall_rules.ha-lg-tv.destination.invert_ips, false)
    )
    error_message = "HA may initiate TCP only to the reserved LG TV's webOS ports in Home, with stateful replies."
  }
}

run "ha_iot_access_is_limited_to_the_light_and_coordinator" {
  command = plan

  assert {
    condition = (
      local.dhcp_reservations["tv-ambient"].network == "stardust" &&
      local.dhcp_reservations["tv-ambient"].ip == "10.0.50.124" &&
      local.dhcp_reservations["tv-ambient"].allow_dynamic_pool &&
      local.private_dns_records["tv-ambient"].name == "tv-ambient.thecavespace.net" &&
      local.private_dns_records["tv-ambient"].address == local.dhcp_reservations["tv-ambient"].ip &&
      toset([for name, rule in local.firewall_rules : name
        if rule.source.zone == "launchpad" && rule.destination.zone == "stardust"
      ]) == toset(["ha-zigbee", "ha-office-light"]) &&
      toset([for name, rule in local.firewall_rules : name
        if rule.source.zone == "stardust" && rule.destination.zone == "launchpad"
      ]) == toset(["camera-mqtt"])
    )
    error_message = "HA may reach only the Zigbee coordinator and declared Yeelight in IoT; cloud Tuya needs no direct allowance and IoT may initiate a connection to Servers only for the camera's MQTT publishing."
  }
}

run "office_light_access_is_limited_to_ha_tcp_control" {
  command = plan

  assert {
    condition = (
      local.dhcp_reservations["office-light"].network == "stardust" &&
      local.dhcp_reservations["office-light"].ip == "10.0.50.167" &&
      local.dhcp_reservations["office-light"].allow_dynamic_pool &&
      local.private_dns_records["office-light"].address == local.dhcp_reservations["office-light"].ip &&
      local.private_dns_records["office-light"].name == "office-light.thecavespace.net" &&
      toset([for name, rule in local.firewall_rules : name
        if try(rule.destination.ips == [local.dhcp_reservations["office-light"].ip], false)
      ]) == toset(["ha-office-light"]) &&
      local.firewall_rules.ha-office-light.source.zone == "launchpad" &&
      local.firewall_rules.ha-office-light.source.ips == ["10.0.70.12"] &&
      local.firewall_rules.ha-office-light.destination.zone == "stardust" &&
      local.firewall_rules.ha-office-light.destination.ports == "55443" &&
      local.firewall_rules.ha-office-light.protocol == "tcp" &&
      local.firewall_rules.ha-office-light.ip_version == "IPV4" &&
      try(local.firewall_rules.ha-office-light.reply, true) &&
      try(local.firewall_rules.ha-office-light.track_state, true) &&
      !try(local.firewall_rules.ha-office-light.source.invert_ips, false) &&
      !try(local.firewall_rules.ha-office-light.destination.invert_ips, false)
    )
    error_message = "Only HA's worker may initiate Yeelight TCP55443 at the reserved office light address, with stateful replies and no reverse initiation."
  }
}

run "sonoff_address_and_services_are_scoped" {
  command = plan
  assert {
    condition = (
      local.dhcp_reservations["sonoff-zigbee"].network == "stardust" &&
      local.dhcp_reservations["sonoff-zigbee"].ip == "10.0.50.182" &&
      local.dhcp_reservations["sonoff-zigbee"].allow_dynamic_pool &&
      local.private_dns_records["sonoff-zigbee"].name == "zigbee.thecavespace.net" &&
      local.private_dns_records["sonoff-zigbee"].address == local.dhcp_reservations["sonoff-zigbee"].ip &&
      toset([for name, rule in local.firewall_rules : name
        if try(rule.destination.ips == [local.dhcp_reservations["sonoff-zigbee"].ip], false)
      ]) == toset(["ha-zigbee", "admin-zigbee"]) &&
      local.firewall_rules.ha-zigbee.source.zone == "launchpad" &&
      local.firewall_rules.ha-zigbee.source.ips == ["10.0.70.12"] &&
      local.firewall_rules.ha-zigbee.destination.ports == "6638" &&
      local.firewall_rules.admin-zigbee.source.zone == "apollo" &&
      local.firewall_rules.admin-zigbee.destination.ports == "80" &&
      alltrue([for name in ["ha-zigbee", "admin-zigbee"] :
        local.firewall_rules[name].destination.zone == "stardust" &&
        local.firewall_rules[name].protocol == "tcp" &&
        local.firewall_rules[name].ip_version == "IPV4" &&
        try(local.firewall_rules[name].reply, true) &&
        try(local.firewall_rules[name].track_state, true) &&
        !try(local.firewall_rules[name].source.invert_ips, false) &&
        !try(local.firewall_rules[name].destination.invert_ips, false)
      ])
    )
    error_message = "Only HA's worker may reach coordinator TCP6638 and Admin its HTTP console, at the reserved IoT address with stateful replies."
  }
}

run "home_https_uses_only_its_private_gateway" {
  command = plan
  assert {
    condition = (
      local.private_dns_records == {
        unifi             = { name = "unifi.thecavespace.net", address = "10.0.80.1" }
        home-assistant    = { name = "ha.thecavespace.net", address = "10.0.70.200" }
        crafty-controller = { name = "crafty-controller.thecavespace.net", address = "10.0.70.201" }
        argocd            = { name = "argocd.thecavespace.net", address = "10.0.70.201" }
        n8n               = { name = "n8n.thecavespace.net", address = "10.0.70.201" }
        n8n-webhook       = { name = "n8n-webhook.thecavespace.net", address = "10.0.70.201" }
        grafana           = { name = "grafana.thecavespace.net", address = "10.0.70.201" }
        sealed-secrets    = { name = "sealed-secrets.thecavespace.net", address = "10.0.70.201" }
        vault             = { name = "vault.thecavespace.net", address = "10.0.70.201" }
        home-assistant-backend = {
          name = "ha-backend.thecavespace.net", address = local.server_reservations["worker-01"].ip
        }
        minecraft-atm = {
          name = "atm.mc.thecavespace.net", address = local.server_reservations["worker-01"].ip
        }
        tv-ambient = {
          name = "tv-ambient.thecavespace.net", address = local.dhcp_reservations["tv-ambient"].ip
        }
        lg-tv = {
          name = "lg-tv.thecavespace.net", address = local.dhcp_reservations["lg-tv"].ip
        }
        moonlightos = {
          name = "moonlightos.thecavespace.net", address = local.dhcp_reservations["moonlightos"].ip
        }
        office-light = {
          name = "office-light.thecavespace.net", address = local.dhcp_reservations["office-light"].ip
        }
        front-door-camera = {
          name = "front-door-camera.thecavespace.net", address = local.dhcp_reservations["front-door-camera"].ip
        }
        sonoff-zigbee = {
          name = "zigbee.thecavespace.net", address = local.dhcp_reservations["sonoff-zigbee"].ip
        }
        mosquitto = { name = "mqtt.thecavespace.net", address = "10.0.70.202" }
      } &&
      local.firewall_rules.home-ha-https.source.zone == "orbit" &&
      local.firewall_rules.home-ha-https.destination.ips == [local.private_dns_records["home-assistant"].address] &&
      !can(local.firewall_rules.home-ha-https.destination.clients)
    )
    error_message = "Private browser names must use their own VIP; the HA backend must use the reserved worker and Home HTTPS only the HA VIP."
  }
}

run "minecraft_name_discovers_the_private_nodeport" {
  command = plan
  assert {
    condition = local.private_dns_srv_records == {
      minecraft-atm = {
        name          = "_minecraft._tcp.atm.mc.thecavespace.net"
        target_record = "minecraft-atm"
        port          = 30000
      }
    }
    error_message = "Minecraft Java must discover port 30000 on the private worker using its owned A record."
  }
}

run "shared_media_port_uses_home" {
  command = plan
  assert {
    condition = (
      length(local.devices["voyager-01"].ports) == 6 &&
      local.devices["voyager-01"].ports.home.index == 2 &&
      local.devices["voyager-01"].ports.home.profile == "access-orbit"
    )
    error_message = "The shared media port must use Home."
  }
}

run "management_paths_preserve_admin_servers_and_ap" {
  command = plan
  assert {
    condition = (
      local.devices["switch-desk"].management_network == "mission-control" &&
      local.devices["switch-rack"].management_network == "mission-control" &&
      length(local.devices["switch-desk"].ports) == 5 &&
      local.devices["switch-desk"].ports.admin.index == 1 &&
      local.devices["switch-desk"].ports.admin.profile == "access-apollo" &&
      local.devices["switch-desk"].ports.admin-pc.index == 2 &&
      local.devices["switch-desk"].ports.admin-pc.profile == "access-apollo" &&
      length(local.devices["switch-rack"].ports) == 10 &&
      local.devices["switch-rack"].ports.houston.index == 1 &&
      local.devices["switch-rack"].ports.houston.profile == "access-launchpad" &&
      local.devices["voyager-01"].ports.ap.index == 4 &&
      local.devices["voyager-01"].ports.ap.profile == "ap" &&
      local.devices["voyager-01"].ports.ap.poe_mode == "auto" &&
      local.port_profiles.ap.native_network == "mission-control" &&
      toset(local.port_profiles.ap.tagged_networks) == toset(["endeavour", "orbit", "stardust", "apollo"])
    )
    error_message = "Switch management and the AP uplink must preserve Admin, server access, client tags and power."
  }
}

run "vpn_keeps_builtin_membership_and_split_routes" {
  command = plan
  assert {
    condition = (
      local.firewall_zone_network_ids.apollo == ["test-admin"] &&
      alltrue([for ids in values(local.firewall_zone_network_ids) : length(ids) == 1 && !contains(ids, "test-vpn")])
    )
    error_message = "Custom zones must own only their LANs; UniFi owns the VPN network membership."
  }
  assert {
    condition = (
      toset(keys(local.vpn_client_routes)) == toset(keys(local.vpn_peers)) &&
      alltrue([for peer, routes in local.vpn_client_routes : routes == sort(concat(
        ["10.0.70.0/24", "10.0.80.0/24", "10.0.90.0/24", "10.0.100.1/32", "192.168.1.1/32", "192.168.100.1/32"],
        peer == "macbook-01" ? ["10.0.40.119/32"] : []
      ))]) && !contains(keys(local.firewall_rules), "wireguard-handshake")
    )
    error_message = "Split routes must exclude default/client routes, and only macbook-01 may add the Moonlight client's host route; controller-owned WireGuard handshake rules must not be duplicated."
  }
  assert {
    condition = toset([for peer, routes in local.vpn_client_routes : local.vpn_peers[peer].interface_ip
      if contains(routes, "${local.dhcp_reservations["moonlightos"].ip}/32")
    ]) == toset(try(local.vpn_firewall_rules.vpn-moonlightos-ssh.source.ips, []))
    error_message = "The peers that route the Moonlight client must be exactly the peers its SSH rule admits."
  }
}

run "same_vlan_nodes_need_no_router_exceptions" {
  command = plan
  assert {
    condition = (
      local.server_reservations["control-plane-01"].network == "launchpad" &&
      local.server_reservations["worker-01"].network == "launchpad" &&
      alltrue([for name in keys(local.firewall_rules) : !startswith(name, "cluster-")])
    )
    error_message = "Nodes sharing Servers must not retain inter-zone cluster exceptions."
  }
}

run "server_access_uses_reservations_and_zone_permissions" {
  command = plan
  assert {
    condition = (
      alltrue([for key, server in local.server_reservations :
        server.network == "launchpad" && local.server_ipv4_addresses[server.mac] == server.ip
      ]) &&
      local.firewall_rules["houston-01-controller"].source.zone == "launchpad" &&
      local.firewall_rules.home-ha.destination.zone == "launchpad" &&
      local.firewall_rules.home-ha.destination.clients == [local.server_macs["worker-01"]] &&
      local.devices["switch-rack"].ports.worker.index == 7 &&
      local.devices["switch-rack"].ports.worker.profile == "access-launchpad" &&
      local.devices["switch-rack"].ports.control-plane.index == 8 &&
      local.devices["switch-rack"].ports.control-plane.profile == "access-launchpad" &&
      alltrue([for key in keys(local.server_reservations) :
        !contains(keys(local.firewall_rules), "admin-${key}") &&
        !contains(keys(local.vpn_firewall_rules), "vpn-${key}")
      ]) &&
      alltrue([for rule in values(local.firewall_rules) :
        rule.source.zone != "launchpad" || rule.destination.zone != "mission-control"
      ])
    )
    error_message = "Servers must use declared reservations and shared Admin/VPN zone permissions, without blanket Management access."
  }
}

run "switch_uplinks_carry_only_required_tagged_vlans" {
  command = plan
  assert {
    condition = (
      local.port_profiles["switch-trunk"].native_network == "parking" &&
      toset(local.port_profiles["switch-trunk"].tagged_networks) == toset(["stardust", "launchpad", "apollo", "mission-control"]) &&
      alltrue([for port in [
        local.devices["voyager-01"].ports.switches,
        local.devices["switch-desk"].ports.uplink,
        local.devices["switch-desk"].ports.switch-rack,
        local.devices["switch-rack"].ports.uplink
      ] : port.profile == "switch-trunk"]) &&
      local.devices["voyager-01"].ports.switches.index == 1 &&
      local.devices["switch-desk"].ports.uplink.index == 5 &&
      local.devices["switch-desk"].ports.switch-rack.index == 3 &&
      local.devices["switch-rack"].ports.uplink.index == 9
    )
    error_message = "Both ends of each switch link must use Parking native and only IoT, Servers, Admin and Management tags."
  }
}

run "unused_lan_ports_are_parked_and_wan_is_unmanaged" {
  command = plan
  assert {
    condition = (
      local.port_profiles["access-parking"].native_network == "parking" &&
      alltrue(flatten([for device, ports in {
        switch-desk = [4]
        switch-rack = [3, 4, 5, 6, 10]
        voyager-01  = [3, 5, 6]
        } : [for port in ports :
        local.devices[device].ports["parking-${port}"].index == port &&
        local.devices[device].ports["parking-${port}"].profile == "access-parking"
      ]])) &&
      alltrue([for port in values(local.devices["voyager-01"].ports) : port.index != 7])
    )
    error_message = "Unused LAN ports must use Parking without managing the gateway WAN port."
  }
}

run "vpn_permissions_require_admin_pool" {
  command = plan
  assert {
    condition = (
      length(local.vpn_firewall_rules) == 8 &&
      alltrue([for name, rule in local.vpn_firewall_rules :
        rule.source.zone == "vpn" && rule.source.ips == ["10.0.100.0/24"] && rule.ip_version == "IPV4" &&
        contains(["apollo", "launchpad", "mission-control", "gateway", "external"], rule.destination.zone)
        if rule.source.zone == "vpn" && name != "vpn-moonlightos-ssh"
      ]) &&
      local.vpn_firewall_rules.vpn-servers.destination.zone == "launchpad" &&
      local.vpn_firewall_rules.vpn-management.destination.zone == "mission-control" &&
      local.vpn_firewall_rules.vpn-gateway.destination.zone == "gateway" &&
      local.vpn_firewall_rules.vpn-internet.destination.invert_ips &&
      contains(local.vpn_firewall_rules.vpn-internet.destination.ips, "192.168.0.0/16") &&
      local.vpn_firewall_rules.vpn-internet-icmp-errors.destination.ips == ["10.0.100.0/24"] &&
      local.vpn_firewall_rules.vpn-internet-icmp-errors.states == ["RELATED"] &&
      !local.vpn_firewall_rules.vpn-internet-icmp-errors.reply
    )
    error_message = "Only the administrative VPN pool may reach Admin destinations; other private client networks remain excluded, except SSH from macbook-01 to the Moonlight client."
  }
}

run "icmp_errors_require_related_state" {
  command = plan
  assert {
    condition = alltrue([
      for name, rule in local.firewall_rules :
      rule.states == ["RELATED"] && !rule.reply && !can(rule.destination.ports)
      if endswith(name, "-icmp-errors") || endswith(name, "-icmpv6-errors")
    ])
    error_message = "ICMP errors must match RELATED state without relying on TCP/UDP port filters."
  }
}
