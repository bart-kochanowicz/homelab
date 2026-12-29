# Proposal

## Why

Skylab runs all day without anybody in front of it. A full disk, a stopped T3 Code or a failing backup shows only at the next SSH login. Its change `export-machine-metrics` (bart-kochanowicz/skylab#68) offers metrics to addresses on a list; nothing in the homelab asks for them yet (#320).

## What Changes

- **Prometheus asks Skylab for its metrics** every 30 seconds. It keeps only metrics and labels from an exact list, with size limits, and follows no redirect.
- **One router rule:** the worker node to Skylab on TCP `9100`, with stateful replies. #320 asks for all nodes that can run Prometheus; its volume ties it to the worker.
- **Nine alerts** for Skylab, and a dashboard.
- **The built-in alert `TargetDown` gets an exception for Skylab.** Otherwise it sends an email ten minutes after the owner switches the machine off, whatever threshold Skylab's own alert has.

## Capabilities

### New Capabilities

- `skylab-monitoring`: what the homelab accepts from Skylab, and when it alerts.

### Modified Capabilities

- `private-access`: adds the only connection that the cluster may open to Skylab.

## Impact

- **Code:** `system/monitoring/values.yaml`, a new rules file and dashboard there, their tests, `terraform/unifi/firewall.tf` and its tests, `system/monitoring/README.md`, both UniFi guides.
- **Blast radius:** Prometheus reloads its configuration. `TargetDown` is replaced by a copy, so a mistake there would hide a missing target of any service; a test covers it. The router gains one allow rule and its reply.
- **Reversible:** yes, by a revert and another `unifi` apply that removes the rule. Collected metrics expire after 30 days.
- **Depends on** bart-kochanowicz/skylab#68, which should be merged first.
- **Deployment paths:** the automatic ArgoCD sync of `monitoring`; the `unifi` Terraform plan and apply, then moving the two new policies above their denies in UniFi. The apply and the move need the owner's approval.
- **Out of scope:** logs from Skylab, the exporter itself, and any connection from Skylab to the homelab.
