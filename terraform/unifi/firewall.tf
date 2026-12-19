data "unifi_firewall_zone" "builtin" {
  for_each = {
    internal = "Internal"
    external = "External"
    gateway  = "Gateway"
    vpn      = "Vpn"
    hotspot  = "Hotspot"
    dmz      = "Dmz"
  }

  site = var.controller.site
  name = each.value
}

locals {
  sunshine_ipv4_address = local.dhcp_reservations["windowspc-01"].ip

  firewall_zone_network_ids = {
    for key in keys(local.vlan_ids) : key => [module.networks.network_ids[key]]
  }

  server_macs = {
    for key, server in local.server_reservations : key => server.mac
  }

  server_ipv4_addresses = {
    for key, server in local.server_reservations : server.mac => module.reservations.ipv4_addresses[key]
  }

  non_public_destinations = [
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
    "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16", "224.0.0.0/4", "240.0.0.0/4",
    "::/128", "::1/128", "fc00::/7", "fe80::/10", "ff00::/8"
  ]

  firewall_rules = merge(
    {
      for zone in ["endeavour", "orbit", "stardust", "launchpad", "apollo"] : "${zone}-internet" => {
        description = "${zone} to public Internet destinations."
        source      = { zone = zone }
        destination = { zone = "external", ips = local.non_public_destinations, invert_ips = true }
      }
    },
    {
      management-web = {
        description = "Infrastructure web updates and vendor services."
        protocol    = "tcp"
        source      = { zone = "mission-control" }
        destination = { zone = "external", ips = local.non_public_destinations, invert_ips = true, ports = "80,443" }
      }
      management-ntp = {
        description = "Infrastructure time synchronization."
        protocol    = "udp"
        source      = { zone = "mission-control" }
        destination = { zone = "external", ips = local.non_public_destinations, invert_ips = true, ports = "123" }
      }
      admin-servers = {
        description = "Admin access to Servers."
        source      = { zone = "apollo" }
        destination = { zone = "launchpad" }
      }
      admin-management = {
        description = "Admin access to network infrastructure."
        source      = { zone = "apollo" }
        destination = { zone = "mission-control" }
      }
      admin-gateway = {
        description = "Admin access to gateway administration."
        source      = { zone = "apollo" }
        destination = { zone = "gateway" }
      }
      admin-ont = {
        description = "Admin access to WAN-side LEOX management."
        ip_version  = "IPV4"
        source      = { zone = "apollo" }
        destination = { zone = "external", ips = ["192.168.100.1"] }
      }
      houston-01-controller = {
        description = "Houston Terraform access to the UniFi HTTPS API."
        protocol    = "tcp"
        source      = { zone = local.server_reservations["houston-01"].network, clients = [local.server_macs["houston-01"]] }
        destination = { zone = "gateway", ports = "443" }
      }
      home-ha = {
        description = "Home access to Home Assistant."
        protocol    = "tcp"
        ip_version  = "IPV4"
        source      = { zone = "orbit" }
        destination = { zone = local.server_reservations["worker-01"].network, clients = [local.server_macs["worker-01"]], ports = "8123" }
      }
      home-ha-https = {
        description = "Home HTTPS access to the Home Assistant gateway."
        protocol    = "tcp"
        ip_version  = "IPV4"
        source      = { zone = "orbit" }
        destination = { zone = "launchpad", ips = [local.private_dns_records["home-assistant"].address], ports = "443" }
      }
      ha-lg-tv = {
        description = "Home Assistant state tracking and pairing with the LG webOS TV."
        protocol    = "tcp"
        ip_version  = "IPV4"
        source      = { zone = local.server_reservations["worker-01"].network, ips = [local.server_reservations["worker-01"].ip] }
        destination = { zone = local.dhcp_reservations["lg-tv"].network, ips = [local.dhcp_reservations["lg-tv"].ip], ports = "3000,3001" }
      }
      ha-windowspc-wol = {
        description = "Home Assistant Wake-on-LAN magic packets to the Sunshine PC."
        protocol    = "udp"
        ip_version  = "IPV4"
        reply       = false
        source      = { zone = local.server_reservations["worker-01"].network, ips = [local.server_reservations["worker-01"].ip] }
        destination = { zone = "apollo", ips = [local.sunshine_ipv4_address], ports = "9" }
      }
      ha-zigbee = {
        description = "Home Assistant access to the SONOFF Zigbee coordinator."
        protocol    = "tcp"
        ip_version  = "IPV4"
        source      = { zone = local.server_reservations["worker-01"].network, ips = [local.server_reservations["worker-01"].ip] }
        destination = { zone = local.dhcp_reservations["sonoff-zigbee"].network, ips = [local.dhcp_reservations["sonoff-zigbee"].ip], ports = "6638" }
      }
      camera-mqtt = {
        description = "Front-door camera MQTT publishing and its wake-up relay on the Mosquitto broker VIP."
        protocol    = "tcp"
        ip_version  = "IPV4"
        source      = { zone = local.dhcp_reservations["front-door-camera"].network, ips = [local.dhcp_reservations["front-door-camera"].ip] }
        destination = { zone = "launchpad", ips = [local.private_dns_records["mosquitto"].address], ports = "1883,7967" }
      }
      ha-office-light = {
        description = "Home Assistant local control of the office Yeelight ceiling light."
        protocol    = "tcp"
        ip_version  = "IPV4"
        source      = { zone = local.server_reservations["worker-01"].network, ips = [local.server_reservations["worker-01"].ip] }
        destination = { zone = local.dhcp_reservations["office-light"].network, ips = [local.dhcp_reservations["office-light"].ip], ports = "55443" }
      }
      admin-zigbee = {
        description = "Admin access to the SONOFF coordinator web console."
        protocol    = "tcp"
        ip_version  = "IPV4"
        source      = { zone = "apollo" }
        destination = { zone = local.dhcp_reservations["sonoff-zigbee"].network, ips = [local.dhcp_reservations["sonoff-zigbee"].ip], ports = "80" }
      }
      admin-camera-ssh = {
        description = "Admin SSH to the front-door camera, which listens only after a wake-up from the network."
        protocol    = "tcp"
        ip_version  = "IPV4"
        source      = { zone = "apollo" }
        destination = { zone = local.dhcp_reservations["front-door-camera"].network, ips = [local.dhcp_reservations["front-door-camera"].ip], ports = "22" }
      }
      admin-lg-devmode = {
        description = "Admin access to LG Developer Mode SSH and Key Server."
        protocol    = "tcp"
        ip_version  = "IPV4"
        source      = { zone = "apollo" }
        destination = { zone = local.dhcp_reservations["lg-tv"].network, ips = [local.dhcp_reservations["lg-tv"].ip], ports = "9922,9991" }
      }
      admin-moonlightos-ssh = {
        description = "Admin SSH and Ansible access to the Moonlight client."
        protocol    = "tcp"
        ip_version  = "IPV4"
        source      = { zone = "apollo" }
        destination = { zone = local.dhcp_reservations["moonlightos"].network, ips = [local.dhcp_reservations["moonlightos"].ip], ports = "22" }
      }
      home-sunshine-tcp = {
        description = "Home Moonlight pairing and session setup on the Admin PC."
        protocol    = "tcp"
        ip_version  = "IPV4"
        source      = { zone = "orbit" }
        destination = { zone = "apollo", ips = [local.sunshine_ipv4_address], ports = "47984,47989,48010" }
      }
      home-sunshine-udp = {
        description = "Home Moonlight video, audio and control on the Admin PC."
        protocol    = "udp"
        ip_version  = "IPV4"
        source      = { zone = "orbit" }
        destination = { zone = "apollo", ips = [local.sunshine_ipv4_address], ports = "47998-48000" }
      }
      management-inform = {
        description = "Infrastructure inform traffic to the Network controller."
        protocol    = "tcp"
        source      = { zone = "mission-control" }
        destination = { zone = "gateway", ports = "8080" }
      }
      management-stun = {
        description = "Infrastructure STUN traffic to the Network controller."
        protocol    = "udp"
        source      = { zone = "mission-control" }
        destination = { zone = "gateway", ports = "3478" }
      }
    },
    {
      for key in ["control-plane-01", "worker-01"] : "home-minecraft-${key}" => {
        description = "Home access to the Minecraft NodePort."
        protocol    = "tcp"
        ip_version  = "IPV4"
        source      = { zone = "orbit" }
        destination = { zone = local.server_reservations[key].network, clients = [local.server_macs[key]], ports = "30000" }
      }
    },
    {
      for zone in keys(local.vlan_ids) : "${zone}-dns" => {
        description = "${zone} gateway DNS."
        protocol    = "tcp_udp"
        source      = { zone = zone }
        destination = { zone = "gateway", ports = "53" }
      }
    },
    {
      for zone in keys(local.vlan_ids) : "${zone}-ntp" => {
        description = "${zone} gateway time service."
        protocol    = "udp"
        source      = { zone = zone }
        destination = { zone = "gateway", ports = "123" }
      }
    },
    {
      for zone in keys(local.vlan_ids) : "${zone}-dhcp-request" => {
        description = "${zone} DHCP requests."
        protocol    = "udp"
        ip_version  = "IPV4"
        reply       = false
        track_state = false
        source      = { zone = zone, ports = "68" }
        destination = { zone = "gateway", ports = "67" }
      }
    },
    {
      for zone in keys(local.vlan_ids) : "${zone}-dhcp-offer" => {
        description = "${zone} DHCP offers and acknowledgements."
        protocol    = "udp"
        ip_version  = "IPV4"
        reply       = false
        track_state = false
        source      = { zone = "gateway", ports = "67" }
        destination = { zone = zone, ports = "68" }
      }
    },
    {
      for zone in keys(local.vlan_ids) : "${zone}-icmpv6-to-gateway" => {
        description = "${zone} local ICMPv6, including neighbor discovery."
        protocol    = "icmpv6"
        ip_version  = "IPV6"
        reply       = false
        track_state = false
        source      = { zone = zone }
        destination = { zone = "gateway" }
      }
    },
    {
      for zone in keys(local.vlan_ids) : "${zone}-icmpv6-from-gateway" => {
        description = "Gateway local ICMPv6, including neighbor discovery."
        protocol    = "icmpv6"
        ip_version  = "IPV6"
        reply       = false
        track_state = false
        source      = { zone = "gateway" }
        destination = { zone = zone }
      }
    },
    {
      for zone in keys(local.vlan_ids) : "${zone}-gateway-icmp-errors" => {
        description = "Gateway ICMP errors related to tracked ${zone} connections."
        protocol    = "icmp"
        ip_version  = "IPV4"
        reply       = false
        states      = ["RELATED"]
        source      = { zone = "gateway" }
        destination = { zone = zone }
      }
    },
    {
      for zone in keys(local.vlan_ids) : "${zone}-internet-icmp-errors" => {
        description = "Internet ICMP errors related to tracked ${zone} connections."
        protocol    = "icmp"
        ip_version  = "IPV4"
        reply       = false
        states      = ["RELATED"]
        source      = { zone = "external" }
        destination = { zone = zone }
      }
    },
    {
      for zone in keys(local.vlan_ids) : "${zone}-internet-icmpv6-errors" => {
        description = "Internet ICMPv6 errors related to tracked ${zone} connections."
        protocol    = "icmpv6"
        ip_version  = "IPV6"
        reply       = false
        states      = ["RELATED"]
        source      = { zone = "external" }
        destination = { zone = zone }
      }
    },
    {
      for key in ["control-plane-01", "worker-01"] : "home-${key}-icmp-errors" => {
        description = "Registered server ICMP errors related to tracked Home connections."
        protocol    = "icmp"
        ip_version  = "IPV4"
        reply       = false
        states      = ["RELATED"]
        source      = { zone = local.server_reservations[key].network, clients = [local.server_macs[key]] }
        destination = { zone = "orbit" }
      }
    },
    local.vpn_firewall_rules
  )
}

module "firewall" {
  source = "../modules/unifi/firewall"

  site                  = var.controller.site
  name_prefix           = var.name_prefix
  zone_network_ids      = local.firewall_zone_network_ids
  builtin_zone_ids      = { for key, zone in data.unifi_firewall_zone.builtin : key => zone.id }
  guarded_builtin_zones = ["vpn"]
  client_ipv4_addresses = local.server_ipv4_addresses
  rules                 = local.firewall_rules
}
