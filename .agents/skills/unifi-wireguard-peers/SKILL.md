---
name: unifi-wireguard-peers
description: Add a trusted device to the homelab's administrative UniFi WireGuard VPN through Terraform.
---

# Add a UniFi WireGuard peer

1. Confirm the device is intended to have administrative VPN access. Choose a
   stable lowercase, hyphenated peer name. Have the device generate its own
   WireGuard key pair and use its public key. The private key stays on the device.
2. Add the peer to `local.vpn_peers` in `terraform/unifi/vpn.tf`. Pick an unused
   host address in `local.vpn_subnet`, excluding the network, gateway and broadcast
   addresses. Reference `var.vpn_peer_public_keys["<peer>"]` and use the existing
   split routes and firewall policy. The peer gets no SSH to the MoonlightOS client
   (Skylab) unless the user asks for it: that needs its name in
   `local.vpn_moonlightos_ssh_peers`, which adds a firewall source and a route, and
   edits to the tests that pin both and to the rule's description, which names the
   MacBook. Add a placeholder under `vpn_peer_public_keys`
   in `terraform/unifi/terraform.tfvars.example` and a distinct, valid test public
   key in every root test that supplies that map (`rg -n 'vpn_peer_public_keys' terraform/unifi/tests`).
3. Run `terraform fmt -recursive terraform` and `make validate`. Before merging
   the peer change, append its public key to the ignored UniFi `terraform.tfvars`
   and the `UNIFI_VPN_PEER_PUBLIC_KEYS` JSON object in the private
   `bart-kochanowicz/homelab-automation` repository. Verify the complete map against
   the current inputs before replacing the Actions secret. Preserve every existing
   entry. Terraform reads only the keys declared in `local.vpn_peers`, so both
   maps can include the new key before the automatic post-merge plan runs.
4. Use `terraform-plan-review` and the [Actions approval workflow](../../../terraform/README.md#plan-and-apply).
   A peer-only plan creates `module.vpn.unifi_wireguard_peer.this["<peer>"]`
   and updates `wireguard_clients`. Recommend approval only when the plan
   contains those two changes, or, for a peer granted SSH to the MoonlightOS client,
   also in-place updates of the `vpn-moonlightos-ssh` allow and reply policies. If the automatic plan ran before the secret
   update, start a fresh `unifi` workflow run.
5. After apply, retrieve the new peer's settings in a private terminal with the
   [local backend](../../../terraform/LOCAL_PLAN.md) initialized and the Houston
   tunnel open. Set `peer` to the declared name and run from the repository root:

   ```bash
   terraform -chdir=terraform/unifi output -json wireguard_clients | jq -er --arg peer "$peer" '.[$peer]'
   ```

   Apply the settings to the device's tunnel while keeping its generated
   `PrivateKey`. Keep the rendered settings private because they include the WAN
   endpoint. Connect from an external network with other VPNs off. Verify a
   WireGuard handshake, private DNS resolution and access to an Admin service.
