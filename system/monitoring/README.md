# Monitoring

## Dashboards

The `Homelab` folder contains Overview (readiness, GitOps, certificates and backup
age), Resources (CPU, memory, requests, restarts and data disks), and Network
(Cilium, Hubble and private gateway replicas). JSON files live in `dashboards/`;
Kustomize packages them into a ConfigMap watched by Grafana's existing sidecar.
Edit these files and merge through GitOps. Provisioned dashboards are read-only;
export a UI copy as JSON to bring changes back into the repository. Chart-provided
Kubernetes dashboards remain available alongside them.

Grafana cannot read Secrets through the Kubernetes API, so its sidecars load
dashboards and data sources only from labelled ConfigMaps. Pass a data source's
credentials to Grafana as an environment variable or a mounted Secret and
reference them from the ConfigMap.

## Node names

Talos patches `node-control-plane.yaml` and `node-worker.yaml` persist the
`homelab.thecavespace.net/name` node label. Apply them from the repository root
to existing nodes with the cluster's Talos credentials:

```bash
talosctl -n 10.0.70.11 patch machineconfig \
  --patch @talos/patches/node-control-plane.yaml --mode=no-reboot
talosctl -n 10.0.70.12 patch machineconfig \
  --patch @talos/patches/node-worker.yaml --mode=no-reboot
kubectl --context homelab-prod get nodes -L homelab.thecavespace.net/name
```

Kube-state-metrics exports only this allowed node label. It cannot read Secrets, so
`kube_secret_*` metrics do not exist. Recording rules `homelab:node_info` and
`homelab:node_exporter_info` map Kubernetes nodes and node-exporter instances to
`node_name`. The Homelab Resources dashboard and custom node alert descriptions use
these aliases, falling back to the original names when metadata is missing.
Chart-provided dashboards and alerts keep their upstream formatting. Kubernetes
names remain stable for PV affinity and MetalLB. Historical samples from before the
recording rules retain their original names.

## Metrics retention

Prometheus retains metrics for up to 30 days or 40GB, whichever limit is reached
first. Prometheus uses binary units: 40GB is 40GiB, leaving 20% of the 50Gi PVC
request as headroom for the WAL, head chunks and compaction. Size retention is a
cleanup target, not a hard disk quota; `local-path-nvme` shares the node's filesystem
and does not enforce PVC capacity. See [Prometheus storage](https://prometheus.io/docs/prometheus/latest/storage/).

## Network access

The namespace denies ingress by default
([monitoring.yaml](../network-policies/monitoring.yaml)). Alertmanager accepts
Prometheus, Loki and Grafana on `9093`; Prometheus accepts Grafana and itself on
`9090`. Only Prometheus reaches the config-reloader, kube-state-metrics and
operator metrics. Grafana and Loki keep their own policies. A new datasource,
exporter or alert sender needs an allowance there, followed by a manual sync of
the `network-policies` Application.

## Alerts

Talos scheduler/controller-manager metrics listen on loopback. Their custom alerts
check pod readiness on each control-plane node, not component internals; their
unreachable scrape targets are disabled. ArgoCD health alerts use the dedicated
PodMonitor to avoid duplicate alerts from other scrapes. Node
request alerts warn above 90% allocatable CPU or memory for 15 minutes; cluster-wide
N+1 overcommit alerts are disabled because local-path workloads cannot fail over.
Existing node pressure, filesystem, pod and Prometheus alerts remain enabled.

Request panels and alerts exclude `Succeeded`/`Failed` pods and deduplicate scrapes.
Per pod, they take the larger of the application-container sum and the largest
ordinary init-container request. Current workloads use no pod-level requests,
native init sidecars or RuntimeClass overhead; introducing these requires updating
the calculation or collecting the scheduler's effective pod-resource metrics.

Unexpected Cilium drops alert above 1 packet/second per reason for 10 minutes.
Policy denials, load-balancer source rejection and unsupported L2/L3 protocols are
visible on the Network dashboard but do not send emails. Cilium and ArgoCD use
PodMonitors; missing scrapes alert separately. Backup age comes from completed
K8up Backup resources for Home Assistant, n8n, Grafana and the Crafty panel.
Failures and stalled preparation alert separately; a success older
than 36 hours warns that a daily schedule was missed. The weekly Crafty panel
backup warns after eight days; its failures use the same alerts. Job completion
measures backup execution; isolated restore tests remain a separate operational check.
K8up status is scraped from Kubernetes; its Pushgateway output is disabled.

[Loki and Alloy](../logging/README.md) provide application logs and Minecraft
backup alerts. The Loki datasource is available in Grafana Explore.

Run `make validate-monitoring` to render monitoring and test rules with the pinned
`promtool`. Full repository validation also runs these tests.

Control-plane ServiceMonitors use a shared ScrapeClass with the projected,
rotating ServiceAccount token. No long-lived token Secret is created. Synchronize
the matching Prometheus Operator CRDs before updating the monitoring application.

## Email notifications

Prometheus and Alertmanager run on the worker. If the worker, the power or the
internet connection fails, no email leaves the house. The
[outage alarm](#outage-alarm) reports that silence from outside.

Alertmanager sends through Cloudflare Email Service: `smtp.mx.cloudflare.net:465`
with implicit TLS, user `api_token`. The password is the account API token
`homelab-alertmanager-email`, which has only **Email Sending: Edit** and does not
expire. Every recipient must be a verified destination address in Cloudflare; the
free plan refuses others. Recipient addresses and SMTP credentials are stored
together in the `alertmanager-email` SealedSecret.
Operational alerts include recovery notifications. Watchdog sends a separate
delivery check every seven days; ten-day notification retention preserves that interval.
Email links open Grafana alert groups using the provisioned `Alertmanager` data source.

Edit the ignored `.secrets/alertmanager-email.yaml` and validate it with the
matching Alertmanager version's `amtool check-config`. Use
[Sealed Secrets Web](../sealed-secrets-web/README.md) to seal Secret
`alertmanager-email` in `monitoring` with the `alertmanager.yaml` and
`email.tmpl` keys. The latter contains `system/monitoring/alertmanager-email.tmpl`.
Replace `system/monitoring/alertmanager-email-sealed-secret.yaml` and preserve
its `argocd.argoproj.io/sync-wave: "-1"` annotation.

Keep the local file mode `600`. To rotate the token, create a second one with the same
permission under **Manage account > Account API tokens** in Cloudflare, reseal, merge,
and delete the old one after an email arrives. Roll a leaked token instead: its old
value stops working immediately, and alert emails fail until the resealed Secret syncs.

The outage alarm uses the same provider. If Cloudflare stops sending email for the
account, neither path can report it: the weekly emails stop, and Grafana shows
`AlertmanagerFailedToSendAlerts`.

## Outage alarm

Alertmanager posts Watchdog every minute to a
[Cloudflare Worker](../../terraform/modules/cloudflare/heartbeat/). After five
minutes without a signal the Worker emails the operator, repeats the email daily and
sends another when signals return. It sends a test email every seven days. What to
do when an alarm arrives is in the
[runbook](../../docs/security-runbook.md#outage-alarm).

The route and receiver are part of the sealed `alertmanager.yaml`. The route comes
first in `route.routes`; `continue` keeps the weekly delivery check working:

```yaml
- receiver: external-heartbeat
  matchers: [alertname="Watchdog"]
  group_by: [alertname]
  group_wait: 0s
  group_interval: 1m
  # Below group_interval: equal values can skip every other signal.
  repeat_interval: 30s
  continue: true
```

```yaml
- name: external-heartbeat
  webhook_configs:
    - url: https://homelab-heartbeat.<account-subdomain>.workers.dev/signal
      # The end of Watchdog is not a sign of life.
      send_resolved: false
      max_alerts: 1
      http_config:
        authorization:
          credentials: <HEARTBEAT_TOKEN>
```

The address is not a secret, but keep it out of the repository so that nobody
uses up the Worker's daily request limit. `HEARTBEAT_TOKEN` is also an Actions
secret of `homelab-automation`.

The Worker answers `503` when it cannot send email or its own check stopped. That
fires `AlertmanagerFailedToSendAlerts` for the `webhook` integration.

**Trial alarm.** Repeat it after every change to alert delivery. A silence on
Watchdog stops only the signals and the weekly check; other alerts keep working.
Expect the alarm after about six minutes and the recovery email after fifteen:

```bash
kubectl -n monitoring exec alertmanager-kube-prometheus-stack-alertmanager-0 \
  -c alertmanager -- amtool silence add alertname=Watchdog --duration=15m \
  --author=operator --comment="Trial alarm" --alertmanager.url=http://localhost:9093
```

A longer silence on Watchdog raises an alarm too, so silence other alerts by name.

**Rotate the token.** Set the new `HEARTBEAT_TOKEN` in `homelab-automation`,
approve the `cloudflare` plan, then reseal `alertmanager-email` and sync
`monitoring`. Signals fail between the two steps, so an alarm email is expected.
