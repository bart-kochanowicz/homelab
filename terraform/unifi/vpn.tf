locals {
  vpn_subnet = "10.0.100.0/24"
  vpn_port   = 51820
  vpn_peers = {
    macbook-01 = {
      interface_ip = "10.0.100.10"
      public_key   = var.vpn_peer_public_keys["macbook-01"]
    }
    iphone-01 = {
      interface_ip = "10.0.100.11"
      public_key   = var.vpn_peer_public_keys["iphone-01"]
    }
    windowspc-01 = {
      interface_ip = "10.0.100.12"
      public_key   = var.vpn_peer_public_keys["windowspc-01"]
    }
    ipad-01 = {
      interface_ip = "10.0.100.13"
      public_key   = var.vpn_peer_public_keys["ipad-01"]
    }
  }

  # Peers trusted with SSH to the Moonlight client: sets the firewall rule and their route.
  vpn_moonlightos_ssh_peers = ["macbook-01"]

  vpn_shared_client_routes = concat(
    [for key in ["apollo", "launchpad", "mission-control"] :
      "${cidrhost(local.networks[key].subnet, 0)}/${split("/", local.networks[key].subnet)[1]}"
    ],
    ["${cidrhost(local.vpn_subnet, 1)}/32", "${split("/", data.unifi_network.default.subnet)[0]}/32", "192.168.100.1/32"]
  )

  vpn_client_routes = {
    for key in keys(local.vpn_peers) : key => sort(concat(
      local.vpn_shared_client_routes,
      contains(local.vpn_moonlightos_ssh_peers, key) ? ["${local.dhcp_reservations["moonlightos"].ip}/32"] : []
    ))
  }

  vpn_firewall_rules = merge(
    {
      for key, destination in {
        servers    = { zone = "launchpad" }
        management = { zone = "mission-control" }
        gateway    = { zone = "gateway" }
        admin      = { zone = "apollo" }
        ont        = { zone = "external", ips = ["192.168.100.1"] }
        internet   = { zone = "external", ips = [for cidr in local.non_public_destinations : cidr if !strcontains(cidr, ":")], invert_ips = true }
        } : "vpn-${key}" => {
        description = "Administrative WireGuard access to ${key}."
        ip_version  = "IPV4"
        source      = { zone = "vpn", ips = [local.vpn_subnet] }
        destination = destination
      }
    },
    {
      # The firewall module reads empty source ips as any peer, so no peers must mean no rule.
      for key in ["vpn-moonlightos-ssh"] : key => {
        description = "SSH from the administrator's MacBook to the Moonlight client."
        protocol    = "tcp"
        ip_version  = "IPV4"
        source      = { zone = "vpn", ips = [for peer in local.vpn_moonlightos_ssh_peers : local.vpn_peers[peer].interface_ip] }
        destination = { zone = local.dhcp_reservations["moonlightos"].network, ips = [local.dhcp_reservations["moonlightos"].ip], ports = "22" }
      } if length(local.vpn_moonlightos_ssh_peers) > 0
    },
    {
      vpn-internet-icmp-errors = {
        description = "Internet ICMP errors related to tracked administrative VPN connections."
        protocol    = "icmp"
        ip_version  = "IPV4"
        reply       = false
        states      = ["RELATED"]
        source      = { zone = "external" }
        destination = { zone = "vpn", ips = [local.vpn_subnet] }
      }
    }
  )
}

module "vpn" {
  source = "../modules/unifi/vpn"

  site        = var.controller.site
  name        = "${var.name_prefix}wormhole"
  subnet      = local.vpn_subnet
  public_ip   = var.vpn_public_ip
  port        = local.vpn_port
  peers       = local.vpn_peers
  dns_servers = [split("/", local.networks.apollo.subnet)[0]]
  reserved_subnets = concat(
    [for network in values(local.networks) : network.subnet],
    [data.unifi_network.default.subnet, "192.168.100.0/24", "10.244.0.0/16", "10.96.0.0/12"]
  )
}
