# UniFi

Terraform configures the UCG-Fiber LANs and adopted switches/AP. See the
[network layout](../../infra/unifi/README.md) for VLANs and subnets.

| File | Configuration |
| --- | --- |
| [networks.tf](networks.tf) | LANs and port profiles |
| [devices.tf](devices.tf) | Switch/AP ports |
| [reservations.tf](reservations.tf) | Server, PC and IoT DHCP reservations |
| [dns.tf](dns.tf) | Private A/SRV records |
| [wifi.tf](wifi.tf) | SSIDs, security and VLANs |
| [firewall.tf](firewall.tf) | Trust zones and allowed traffic |
| [vpn.tf](vpn.tf) | WireGuard server and peers |
| [settings.tf](settings.tf) | Site settings |

## LANs and ports

DHCP advertises the VLAN gateway as DNS. Networks, profiles, devices and WLANs
have deletion protection. The built-in `Default` LAN and AP/QoS groups are
read-only; managed names/subnets must not overlap Default. Outputs expose
network/profile IDs by logical name.

Trunks exclude every LAN outside their native/tagged set. Include all LANs in
`network_ids` or `reserved_network_ids` when adding a network.

Switches are named by location, so a name survives a hardware replacement:
`switch-desk` (Flex 5) serves the computer desk and `switch-rack` (Flex 8) the
rack with the cluster. Terraform does not set device names in UniFi; keep them
the same there.

| Device / port | Connection | Network |
| --- | --- | --- |
| `switch-desk` / 1–2 | Admin devices | Admin 80 |
| `switch-rack` / 1 | Houston, `10.0.70.10` | Servers 70 |
| `switch-rack` / 2 | SONOFF Dongle Max | IoT 50, untagged only |
| `switch-rack` / 7 | Worker, `10.0.70.12` | Servers 70 |
| `switch-rack` / 8 | Control plane, `10.0.70.11` | Servers 70 |
| Voyager / 2 | Apple TV / LG TV switch | Home 40 |
| Voyager / 4 | U7 Lite | Native Management 90, tagged client VLANs |
| Voyager / 1 ↔ `switch-desk` / 5 | Uplink | Native Parking 999, tagged 50/70/80/90 |
| `switch-desk` / 3 ↔ `switch-rack` / 9 | Uplink | Native Parking 999, tagged 50/70/80/90 |

Switch management is tagged on VLAN 90. AP management is native VLAN 90 without
a Network Override. Unused ports use Parking with no tags; Voyager WAN port 7
is unmanaged.

`switch-rack` port 2 supplies IoT connectivity for SONOFF. This does not grant HA or
Admin access to the coordinator; its verified address and service ports need
explicit firewall rules. Power the dongle separately if the switch has no PoE;
USB power from the worker retains a worker-power dependency.

## Firmware updates

Automatic device updates are off: a switch restart disconnects both cluster nodes.
Update devices by hand in UniFi while someone is at the worker, then check that both
nodes are `Ready`. The gateway's own UniFi OS and application updates have separate
settings in the console, outside Terraform.

Before a UniFi Network update, check every resource type used here against the
provider's changelog and open issues for the new version, and update the provider
first. The [provider constraints](../../infra/unifi/docs/provider-exceptions.md) name the
known blockers. After the update, run a plan and check that every Terraform-managed
firewall policy is still enabled and keeps its source and destination. Do not approve a
plan that creates or destroys objects nobody changed; import the existing objects under
their new IDs instead.

## Wi-Fi and DNS

| SSID | Security | Bands | VLAN |
| --- | --- | --- | --- |
| `cavespace-apollo` | WPA3 | 5 GHz | Admin 80 |
| `cavespace-endeavour` | WPA3 | 2.4/5 GHz | Work 30 |
| `cavespace-orbit` | WPA3 | 2.4/5 GHz | Home 40 |
| `cavespace-stardust` | WPA2-AES | 2.4 GHz | IoT 50 |

Orbit requires WPA3 with PMF. Stardust uses WPA2-AES with optional PMF for
older IoT clients. Use at most 32 bytes for the Stardust passphrase for
compatibility with IoT devices. All WLAN passphrases are write-only.
To rotate one, update `UNIFI_WIFI_PASSPHRASES` (and local `terraform.tfvars`),
then set that WLAN's `passphrase_version` in `wifi.tf` to 1, or increment it.
The controller receives the passphrase only on create or when the version
changes.
Site mDNS proxy is disabled.

UniFi resolves directly to `10.0.80.1` at `unifi.thecavespace.net`, independently
of Kubernetes. Its [native certificate](CERTIFICATE.md) uses automatic renewal.
Admin and administrative WireGuard can reach the console; Houston retains its
controller API exception. HA resolves to the Home VIP; Kubernetes administrative
panels resolve to the Admin VIP.
`ha-backend.thecavespace.net` resolves to the worker for HTTPS on `8123`;
Minecraft A/SRV records select that worker on `30000`. Router and Cilium rules
enforce access. Public DNS and ACME challenge records are outside this root.

## Firewall and VPN

Each LAN has a trust zone. Rules allow specific connections and stateful replies;
other inter-zone IPv4/IPv6 traffic is denied. Same-VLAN traffic bypasses this
firewall. Server rules follow reservation MACs/addresses; renew leases after
changes. Cilium controls Kubernetes traffic.

The MiBoxer FUT037W+ uses Stardust Wi-Fi and DHCP reservation
`tv-ambient.thecavespace.net` (`10.0.50.124`). Home Assistant controls it through
Tuya's cloud; no direct HA-to-controller firewall allowance is configured.
The reservation preserves an address inside the dynamic pool.

The office Yeelight ceiling light uses Stardust and DHCP reservation
`office-light.thecavespace.net` (`10.0.50.167`). Enable LAN Control in the
Yeelight app and add it manually in HA. Only the HA worker may initiate TCP
`55443`, with stateful replies. Leave music mode disabled; cross-VLAN discovery
and lamp-initiated connections are not forwarded.

SONOFF Dongle Max uses `zigbee.thecavespace.net` (`10.0.50.182`) in IoT on
`switch-rack` port 2. Its reservation preserves the current dynamic-pool address.
HA's worker may reach TCP `6638`; Admin may reach the web console on TCP `80`,
both with stateful replies. Select DHCP in the dongle console rather than
Smart IP, which caches its first lease as a static address. Verify installed
firmware and coordinator/TCP settings before adding ZHA. Use a strong console
password and restrict the dongle's ZHA/Z2M IP whitelist to HA's worker.

The RH-PD10 camera uses DHCP reservation `10.0.50.190` and private DNS name
`front-door-camera.thecavespace.net` in IoT. The reservation preserves its
current dynamic-pool address. Two rules name it. `admin-camera-ssh` lets Admin
open TCP `22`: the camera listens there only after a wake-up from the network and takes
only a public key; its web interface on port 80 stays closed. `camera-mqtt`: the
camera's address may open TCP `1883` (MQTT) and `7967` (the wake-up relay that its
Wi-Fi coprocessor keeps a connection to while the camera sleeps) to the Mosquitto VIP
`10.0.70.202` in Servers, with stateful replies. `mqtt.thecavespace.net` resolves to that VIP for Home
Assistant. IoT may initiate no other connection to Servers.

The LG C4's built-in Ethernet port uses DHCP reservation `10.0.40.107` and private DNS name
`lg-tv.thecavespace.net` in Home. HA's worker may reach TCP `3000,3001` with
stateful replies. Add LG webOS TV manually by hostname and approve pairing
on the powered-on TV. Cross-VLAN discovery and Wake-on-LAN broadcasts are not
forwarded; the Moonlight client in Home sends the TV's magic packet.
Admin can reach TCP `9922` for Developer Mode SSH and `9991` for its Key Server;
enable Key Server on the TV when fetching the SSH key. Key Server serves the key
over HTTP, so use it only from trusted Admin devices.

Moonlight clients in Home can reach Sunshine at `10.0.80.127` in Admin using
TCP `47984,47989,48010` and UDP `47998-48000`, with stateful replies. Terraform
reserves this address for `windowspc-01`, explicitly allowing it inside the DHCP
pool. Keep the PC configured for DHCP. Add
`10.0.80.127` manually in Moonlight on Apple TV/iPad and enter the pairing PIN
in Sunshine on the PC. The PC firewall must allow these ports from
`10.0.40.0/24`. Sunshine uses its default port family; its web UI (`47990`)
and cross-VLAN discovery remain unavailable from Home.

The MoonlightOS kiosk (Lenovo M720q) uses its wired port, DHCP reservation
`10.0.40.119` and private DNS name `moonlightos.thecavespace.net` in Home. The
reservation preserves its dynamic-pool address. It streams through the Sunshine
rules above. Admin may reach it only on TCP `22` for SSH and Ansible, with
stateful replies. The `macbook-01` WireGuard peer has the same SSH access
(`vpn-moonlightos-ssh`); other peers have none, and ping is not forwarded.
`local.vpn_moonlightos_ssh_peers` in `vpn.tf` lists the peers with this access. It sets
both the rule's sources and the `/32` route in those peers' `AllowedIPs`. A shell on the
client can connect onward to the rest of Home, so list only devices trusted with that.

`ha-windowspc-wol` lets HA's worker send Wake-on-LAN magic packets (UDP `9`) to the
Sunshine PC's reserved address, the only Servers-to-Admin allow rule; it has no
reply rule. Broadcasts do not
cross VLANs, so the packet is routed unicast and reaches a sleeping PC only while the
gateway can resolve its address; see the
[Moonlight console](../../docs/security-runbook.md#moonlight-console) runbook.

Allow/reply rules must precede denies. `firewall_policy_order` checks indices;
the provider cannot reorder existing rules. Correct the order in UniFi when
needed. See [provider constraints](../../infra/unifi/docs/provider-exceptions.md).

`cavespace-wormhole` uses WAN1 UDP `51820`, pool `10.0.100.0/24` and the built-in
VPN zone. Clients have Admin access through split routes; ordinary Internet
traffic stays outside the tunnel. UniFi owns the handshake rule and VPN zone
membership. WAN/PPPoE, LEOX and mDNS are administrator-managed.

The server listens on `any` so startup does not require the PPPoE address to
exist yet. Client settings still advertise `vpn_public_ip`.

Client private keys stay on devices; server private keys remain in protected
state/backups. Add/revoke `vpn_peers` through [plan and apply](../README.md#plan-and-apply).
Get client settings locally and retain the device's existing `PrivateKey`:

```bash
terraform output -json wireguard_clients | jq -r '."macbook-01"'
```

Settings include the WAN endpoint; refresh them after server address changes.
When only the routes change, edit `AllowedIPs` in the device's existing tunnel and
reconnect; importing the output as a new tunnel would leave it without a `PrivateKey`.
`AllowedIPs` only routes traffic, and the device's owner can change it; the firewall
decides what a peer reaches.
Test remote access from an external network with other VPNs disabled.

## Private inputs

Local inputs live in ignored `terraform.tfvars`; Actions reads private secrets:

| Input | Actions secret |
| --- | --- |
| `infrastructure_macs` | `UNIFI_INFRASTRUCTURE_MACS` |
| `wifi_passphrases` (`apollo`, `endeavour`, `orbit`, `stardust`) | `UNIFI_WIFI_PASSPHRASES` |
| `vpn_public_ip` | `UNIFI_VPN_PUBLIC_IP` |
| `vpn_peer_public_keys` | `UNIFI_VPN_PEER_PUBLIC_KEYS` |

`infrastructure_macs` includes `windowspc-01`, the LG TV's built-in Ethernet MAC
(`lg-tv`), the Moonlight client's wired MAC (`moonlightos`), and the Wi-Fi MACs for
`tv-ambient`, `front-door-camera`, `office-light` and the wired MAC for `sonoff-zigbee`. Keep
local inputs and the private automation repository's `UNIFI_INFRASTRUCTURE_MACS`
secret consistent before planning.

Device MACs appear in import diagnostics and state. [Local plans](../LOCAL_PLAN.md)
use the controller's public certificate chain. Network-policy changes also
need a manual ArgoCD sync.
