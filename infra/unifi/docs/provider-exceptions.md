# UniFi provider constraints

These settings depend on UniFi API behavior or sit outside Terraform ownership.
Review them after provider/controller upgrades, especially policy ordering,
network overrides, write-only credentials and administrator-managed settings.

| Object | Constraint | Owner |
| --- | --- | --- |
| Built-in `Default` LAN | Read-only `data.unifi_network.default`; provider `enabled=false` does not describe LAN availability. | Administrator |
| Port profile tags | The provider omits `tagged_networkconf_ids`. Custom trunks use `excluded_networkconf_ids` for every LAN outside the native/tagged set. | Terraform |
| Unrouted VLAN DHCP | Omit `dhcp_server`. Provider defaults otherwise differ from the controller response and cause an inconsistent apply result. | Terraform |
| Wi-Fi passphrases | `passphrase_wo` is sent only on create or when `passphrase_wo_version` changes. Rotate a passphrase by updating the secret and setting the WLAN's `passphrase_version` to 1, or incrementing it. | Terraform |
| Disabled PPSK keys | The provider omits disabled keys from state. Check the controller for retained keys and clear them when revoking PPSK access. | Administrator |
| Device ports | Declared overrides replace each port entry. Undeclared ports are preserved, but the provider sends the complete override array. | Terraform |
| Firewall order | Policy indices are read-only. Allow/reply rules must sit above their zone-pair denies; new rules may need manual reordering. | Administrator |
| Object identifiers | Network 11 gives existing objects new IDs. Provider 0.70 finds firewall zones, policies and DNS records again by name (DNS records by name, type and value) only while exactly one object matches, so never create a second one with the same name in the UI. It does not find WireGuard peers: stay on Network 10.6 until a release contains [the fix](https://github.com/ubiquiti-community/terraform-provider-unifi/pull/795), or the plan creates every peer a second time. | Terraform |
| Firewall client targets | Network 10.6.106 rejects `CLIENT` destinations. Rules use `CLIENT` sources and explicit destination IPv4 addresses, including replies. | Terraform |
| WireGuard zone | Network 10.6.106 keeps the server network in built-in `Vpn`. Rules scope access to the VPN pool and override built-in permissions. | Terraform / controller |
| WireGuard server key | If UniFi omits `wireguard_public_key`, derive it from the existing private key with `OJFord/wireguard`. Both copies remain in protected state. | Terraform / controller |
| Site `mgmt` settings | Every write makes UniFi replace its legacy `x_api_token`; the plan does not show it. Terraform signs in with other credentials. Do not import `unifi_setting`: that reads every section, including secrets, into state. | Terraform |
| Site mDNS | No provider setting; the proxy is disabled and discovery stays within each VLAN. | Administrator |
| Console certificate | Native UniFi OS manages Let's Encrypt issuance and automatic renewal through Cloudflare DNS-01. Terraform uses the system CA store and `https://unifi.thecavespace.net`. | UniFi OS / administrator |
| WAN | UPnP/NAT-PMP disabled; no public application forwarding. PPPoE and LEOX route/SNAT are outside this root. | Administrator |
