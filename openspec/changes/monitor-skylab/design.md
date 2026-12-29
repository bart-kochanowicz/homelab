# Design

## Context

- Skylab answers on `http://skylab.thecavespace.net:9100/metrics` with Debian's node exporter and its own `skylab_*` metrics. Its kernel drops every asking address that is not in its private inventory.
- Skylab runs code that nobody has read. Its answers are input from an untrusted machine.
- Prometheus runs on the worker, where its volume is. Pods leave the node with the node's address, so Skylab and the router see the worker.
- Houston is scraped through a `ScrapeConfig` with a static target.
- The router denies Servers to Home except for named services.
- *(tried)* marks what was tested on 2026-12-29 with the deployed Prometheus version or the rendered chart, in part by the review of this proposal.

## Goals / Non-Goals

**Goals:** the owner learns about a problem without logging in; switching Skylab off stays quiet; a compromised Skylab cannot use Prometheus to reach the homelab or to imitate another service.

**Non-Goals:** logs; seeing the last seconds before a hang; hiding the metrics from the home network.

## Decisions

### 1. A raw scrape job instead of a `ScrapeConfig`

The job goes into `prometheusSpec.additionalScrapeConfigs` in `values.yaml`:

- `follow_redirects: false`. Prometheus follows redirects by default: a target that answered with one made it send the request to another address *(tried)*. A compromised Skylab could call any internal HTTP address through it. With the setting off, no such request was sent *(tried)*. A `ScrapeConfig` has no field for it.
- `metric_relabel_configs` keeps an **exact list of metric names**, those that the alerts and the dashboard use, and an exact list of labels. Many homelab alerts select a metric name without a job, so an invented `certmanager_certificate_ready_status` would raise a false alarm. A pattern such as `node_.+` is not enough: the chart's own recorded series start with `node_` too, and a forged one met the condition of `KubeletPlegDurationHigh` *(tried)*.
- `honor_labels` stays off, so Skylab cannot set `job` or `instance`. `honor_timestamps: false` ignores invented times.
- `sample_limit: 1000`, `body_size_limit` and limits for the number and length of labels bound each answer. The first scrape shows whether they fit.

Limits for one answer do not bound new series over time. With a changing label value, 874,005 series took 1.49 GB of memory *(tried)*. At 1000 samples every 30 seconds, the worst case is about 360,000 new series in three hours, by that ratio about 0.6 GB of the container's 4 GiB. An alert reports it. The lists must keep `__name__`, `job` and `instance`.

The chart stores this job in a Secret that it generates. It contains no credential, so the rule about SealedSecrets is not affected.

Rejected: *`ScrapeConfig`*, for the redirects. *`ServiceMonitor`* has the field, but needs a hand-written endpoint, which ArgoCD ignores by default.

### 2. Its own job name

The job is `skylab`, not `node-exporter`. The chart's node alerts and most of its dashboards select `job="node-exporter"`, so they do not mix a machine outside the cluster with its nodes or alert twice. A few recorded totals of the chart have no such filter and would include Skylab's CPU and network. No alert or dashboard here uses them.

### 3. `TargetDown` without Skylab

The rendered `TargetDown` fires for a job `skylab` after ten minutes *(tried)*. The chart cannot change its expression, so `defaultRules.disabled.TargetDown` removes it *(tried)* and `homelab.platform` gets a copy with `job!="skylab"`, the same delay, severity and text. A test compares the copy with the chart's version, so that a chart update cannot leave it behind.

Rejected: *an Alertmanager route or inhibition*. Its configuration is sealed and cannot be tested here.

### 4. Alerts

| Alert | Condition | For |
| --- | --- | --- |
| `SkylabDown` | `up` is 0, or the job is missing | 1 h |
| `SkylabRestarting` | three or more restarts in a day | – |
| `SkylabDiskSpaceLow` | `node_filesystem_avail_bytes` below 15 % of the size of `/` | 30 min |
| `SkylabT3CodeStopped` | `skylab_user_service_active` of T3 Code is 0 | 15 min |
| `SkylabBackupStale` | `skylab_backup_last_success_timestamp_seconds` older than three days | 1 h |
| `SkylabOutOfMemory` | `skylab_slice_oom_kills_total` rose in the last hour | – |
| `SkylabUnitFailed` | `node_systemd_units{state="failed"}` above 0 | 15 min |
| `SkylabMetricsStale` | `node_textfile_mtime_seconds` is missing, or ten minutes behind `node_time_seconds` | 5 min |
| `SkylabTooManySeries` | `scrape_series_added` far above normal over an hour | – |

- All have severity `warning`. The thresholds are proposals; #320 leaves them to the owner.
- **Every expression aggregates to `job` and `instance`.** Labels from Skylab must not reach an alert: two series that differed only in `severity` made a rule fail, which silenced the alert and counted towards the critical `PrometheusRuleFailures` *(tried)*.
- **All except `SkylabDown`, `SkylabRestarting` and `SkylabTooManySeries` require `up == 1`.** Otherwise a rule over the last hour keeps firing after the machine is switched off *(tried)*. A machine that keeps restarting is often down, and Skylab controls `up`: a failed scrape now and then would silence the alert about its own series *(tried)*. These two can therefore outlast a power-off, by up to a day and an hour.
- `SkylabOutOfMemory` also covers a counter that starts above zero. `increase()` alone misses a kill in a new slice, and one after a restart *(tried)*. A value above zero within an hour of `node_boot_time_seconds` covers the second case *(tried)*.
- `SkylabUnitFailed` uses the total. `node_systemd_unit_state` covers only the units on Skylab's list.
- `SkylabRestarting` counts resets of `node_time_seconds - node_boot_time_seconds`, so that small corrections of the clock do not count.
- `SkylabBackupStale` stays silent until Skylab reports a first backup (#318); #319 adds an independent check on Houston.

#320 suggests 15 minutes for no answer. One hour keeps short work on the machine quiet. Each good scrape starts the hour again, which is why repeated restarts have an alert of their own. **A single hang that the hardware watchdog ends within minutes raises none**; the dashboard shows restarts of the last 30 days.

An answer that Prometheus rejects also counts as no answer, so the text of `SkylabDown` names that case. The chart's general alerts for exceeded limits and duplicate samples can fire as well. They blame Prometheus and do not name Skylab; the monitoring guide says so.

### 5. One router rule from one node

`skylab-metrics` allows TCP `9100` from the worker's reserved address to Skylab's, IPv4 only, with stateful replies. Both come from the reservations. Everything on the worker shares that address, so other pods there could read the metrics too; they contain no secret.

UniFi puts new policies below the denies. As in #319, the owner moves the allow and the reply up after the apply, which ends with an order error until then. One apply can carry both changes.

### 6. Dashboard

`dashboards/skylab.json`, in the existing `Homelab` folder: up time and restarts, disk, temperatures, memory, CPU, memory and waiting time by slice, T3 Code, gaming session, last backup.

## Risks / Trade-offs

- [Skylab invents plausible values, such as a fresh backup] → Accepted. For backups, Houston's own check in #319 does not trust Skylab.
- [Skylab invents new label values within the limits] → `SkylabTooManySeries` reports it. Until the owner removes the job, it uses memory and shortens the 40 GB history.
- [DNS fails] → Skylab looks down after an hour. The name avoids a second copy of its address.
- [The numbers travel without encryption] → Accepted by Skylab's design; they are no secret.

## Migration Plan

1. bart-kochanowicz/skylab#68 is merged.
2. Merge. ArgoCD syncs `monitoring`, and the target is down at first.
3. Apply the `unifi` plan, exactly two policies to add, and move them above their denies.
4. The Skylab side adds the asking address to its private inventory and runs its role. It is the `worker-01` address in `terraform/unifi/reservations.tf`.
5. The target is up. If this takes longer than an hour, one `SkylabDown` email arrives.
6. Stop T3 Code by hand and wait for the email; a second one reports the recovery. Verify that another Home device gets no answer.

Rollback: revert the change, apply the `unifi` plan that removes the rule, and empty the list on Skylab.

## Open Questions

For the owner:

1. After how long should a switched-off Skylab send an email: one hour, longer, or never?
2. Should every restart send an email, or only three in a day? Every restart would report a single hang that the watchdog ends, but also planned restarts.
