locals {
  private_dns_records = {
    unifi = {
      name    = "unifi.thecavespace.net"
      address = split("/", local.networks.apollo.subnet)[0]
    }
    home-assistant = {
      name    = "ha.thecavespace.net"
      address = "10.0.70.200"
    }
    crafty-controller = {
      name    = "crafty-controller.thecavespace.net"
      address = "10.0.70.201"
    }
    argocd = {
      name    = "argocd.thecavespace.net"
      address = "10.0.70.201"
    }
    n8n = {
      name    = "n8n.thecavespace.net"
      address = "10.0.70.201"
    }
    n8n-webhook = {
      name    = "n8n-webhook.thecavespace.net"
      address = "10.0.70.201"
    }
    grafana = {
      name    = "grafana.thecavespace.net"
      address = "10.0.70.201"
    }
    semaphore = {
      name    = "semaphore.thecavespace.net"
      address = "10.0.70.201"
    }
    sealed-secrets = {
      name    = "sealed-secrets.thecavespace.net"
      address = "10.0.70.201"
    }
    vault = {
      name    = "vault.thecavespace.net"
      address = "10.0.70.201"
    }
    mosquitto = {
      name    = "mqtt.thecavespace.net"
      address = "10.0.70.202"
    }
    home-assistant-backend = {
      name    = "ha-backend.thecavespace.net"
      address = local.server_reservations["worker-01"].ip
    }
    tv-ambient = {
      name    = "tv-ambient.thecavespace.net"
      address = local.dhcp_reservations["tv-ambient"].ip
    }
    office-light = {
      name    = "office-light.thecavespace.net"
      address = local.dhcp_reservations["office-light"].ip
    }
    lg-tv = {
      name    = "lg-tv.thecavespace.net"
      address = local.dhcp_reservations["lg-tv"].ip
    }
    moonlight-01 = {
      name    = "moonlight-01.thecavespace.net"
      address = local.dhcp_reservations["moonlight-01"].ip
    }
    sonoff-zigbee = {
      name    = "zigbee.thecavespace.net"
      address = local.dhcp_reservations["sonoff-zigbee"].ip
    }
    front-door-camera = {
      name    = "front-door-camera.thecavespace.net"
      address = local.dhcp_reservations["front-door-camera"].ip
    }
    minecraft-atm = {
      name    = "atm.mc.thecavespace.net"
      address = local.server_reservations["worker-01"].ip
    }
  }

  private_dns_srv_records = {
    minecraft-atm = {
      name          = "_minecraft._tcp.atm.mc.thecavespace.net"
      target_record = "minecraft-atm"
      port          = 30000
    }
  }
}

module "private_dns" {
  source = "../modules/unifi/dns"

  site        = var.controller.site
  records     = local.private_dns_records
  srv_records = local.private_dns_srv_records
}
