# Worker lost its address after a switch update

| | |
| --- | --- |
| Date | 2026-12-23 |
| Outage | 03:01–15:31 CET, 12 h 30 min |
| Detected | About 15:10, by a person: Home Assistant did not open |
| Alert received | None |
| Data loss | None found. The nightly Home Assistant backup finished at 03:00:50 |

## Summary

The UniFi switches restarted at 03:00 and both Kubernetes nodes lost their link.
The control plane got its DHCP address back. The worker did not: its own host
firewall dropped the router's replies. Almost every application runs on the
worker, including Prometheus and Alertmanager. They noticed the failure within
minutes, but their emails could not leave the disconnected node.

Home Assistant had been updated the day before and was the first suspect. It was
healthy the whole time.

## Impact

- Unavailable: Home Assistant, n8n, Mosquitto, Crafty, Grafana, ArgoCD, Vault and
  the Cloudflare Tunnel.
- ArgoCD's last recorded status stayed `Synced` and `Healthy` during the outage,
  because its controller was offline too.
- The 03:00 webOS Developer Mode renewal failed. The job runs again the next night.
- Vault came back sealed, as after every restart, and needed a manual unseal.

## Timeline

All times are CET.

| Time | Event |
| --- | --- |
| 03:00:11 | The control plane loses its link; it returns at 03:00:46 |
| 03:01:01 | The link drops again for three seconds |
| 03:01:02 | Last heartbeat of the worker |
| 03:01:03 | Cilium on the worker reports `devices=[]` and stops updating its datapath |
| 03:01:19 | The control plane has its address back |
| 03:01:55 | Kubernetes marks the worker `NotReady` |
| 03:07 | Pods are evicted. Replacements stay `Pending`: there is no other worker |
| 03:12 | First alerts fire on the worker: `TargetDown`, `CloudflaredDisconnected` |
| 03:23 | `AlertmanagerClusterFailedToSendAlerts` fires: no email gets out |
| 07:15, 15:01 | The scheduled Remote Access Check passes despite the outage |
| ~15:10 | A person notices that Home Assistant does not work |
| 15:14 | The worker is found unreachable; the diagnosis moves from Home Assistant to the network |
| 15:20 | UniFi shows link on the worker's port, and almost only broadcasts coming from it |
| 15:22–15:25 | The switch port is disabled for over a minute and enabled again. No effect |
| 15:27 | A capture on the control plane shows the worker repeating DHCP Discover |
| 15:29:24 | A temporary DHCP responder gives the worker its address |
| 15:30:32 | The worker is `Ready` |
| 15:31:16 | Home Assistant is ready |
| 15:34:49 | Vault is unsealed |

## Cause

1. **Trigger.** UniFi has automatic device updates enabled at 03:00. Both switches
   restarted within minutes of it and run the same firmware version. The previous
   version was not recorded, so the update itself is inferred.
2. **Root cause.** `homelab-host-firewall` did not admit DHCP replies from the
   router. A DHCP request goes from `0.0.0.0` to broadcast, so Cilium does not
   recognise the router's reply as part of that exchange and applies the ingress
   policy. The worker counted 3363 packets dropped by its host policy, averaging
   341 bytes, the size of a DHCP reply.
3. **Why only the worker.** When the address disappears, Cilium drops the network
   card from its device list. The control plane has another device, `wg0`, so
   Cilium reloaded and released the card. The worker has no other device: Cilium
   logged `direct routing device required but not configured` and kept enforcing the
   old policy on the card.

The gap had existed since the host firewall was introduced in June 2026. A node
that boots gets its address before Cilium starts, and a normal lease renewal
belongs to a tracked connection, so neither revealed it.

## Why no alert arrived

The monitoring detected the outage and could not report it:

- Prometheus and Alertmanager run on the worker. They kept running there, cut off
  from the network.
- From 03:12 Prometheus had firing alerts. By 15:28 Alertmanager had failed 734 of
  742 email attempts.
- `KubeNodeNotReady` and `KubeNodeUnreachable` never fired. They need
  kube-state-metrics, which also ran on the worker and could not reach the API.
- Watchdog, the alert that proves delivery works, sends an email every seven days.
  Its absence would have been noticed a week later at best.
- The Remote Access Check runs outside the house, but tests only that Cloudflare
  refuses requests without a client certificate. Cloudflare does that whether or
  not Home Assistant is up.

Nothing outside the cluster expects a sign of life from it. The same silence would
follow a power cut, an internet outage or a dead worker disk.

## Repair

1. Restarting the switch port did not help, because the worker's firewall stayed
   in place.
2. The worker could not receive a corrected policy either: it had no network.
3. The firewall admits the other node. A one-off pod on the control plane, with
   host networking and only the `NET_RAW` capability, answered DHCP requests from the
   worker's hostname alone. It offered the reserved address and named the router
   as the DHCP server, so that later renewals go to the router. It was deleted after
   use.
4. With an address, the worker rejoined and the applications started on their own.

A reboot of the worker should also have worked, but needs someone at the machine.

## What went well and what did not

- Data stayed safe: volumes remained on the worker and no restore was attempted.
- The diagnosis started with the application, because it had just been updated.
  `kubectl get nodes` shows this kind of failure in seconds.
- The first conclusion was a hardware or cable fault. Port counters in UniFi showed
  that the worker was alive.
- There is no way to restart the worker remotely.

## Follow-up actions

To be alarmed at once, the first two matter most. Target: a phone notification
within ten minutes of losing the worker, the power or the internet connection.

| # | Action | Prevents or detects | Status |
| --- | --- | --- | --- |
| 1 | **External heartbeat.** Send Watchdog every minute to a Cloudflare Worker, which emails after five minutes of silence. Keep the weekly email. See [Outage alarm](../../system/monitoring/README.md#outage-alarm) | Detects any failure that silences the cluster | Done on 2026-12-23 |
| 2 | **Test the heartbeat.** Run the trial alarm, time the email, and repeat after changes to alert delivery | Proves that action 1 works | Done on 2026-12-23: the alarm email arrived about six minutes after the signals stopped |
| 3 | **Tunnel notification.** Enable Cloudflare's tunnel health notification, if the account's plan offers it | Independent second signal | To do |
| 4 | Admit DHCP replies from the router in `homelab-host-firewall`, with a regression test | Prevents this failure | Done and synced on 2026-12-23; the real node is tested by action 6 |
| 5 | Turn off automatic UniFi updates, or move them to a time when someone can react. Check both nodes afterwards | Prevents unattended network restarts | Device updates: [off](../../terraform/unifi/README.md#firmware-updates) since 2026-12-26. Automatic updates of the gateway and its Network application: confirmed off in the UniFi panel on 2026-12-26 |
| 6 | Verify action 4 with a planned link drop on the worker while someone is at the machine | Proves the fix on the real node | To do |
| 7 | Add a way to power-cycle the worker remotely, for example a smart plug that does not depend on Home Assistant, with the BIOS set to start after power loss | Shortens repair | To do |
| 8 | Consider static node addresses in Talos instead of DHCP | Removes the dependency on DHCP | To decide |

A second Alertmanager on the control plane is not on the list: it would still be
silent during a power or internet outage.
