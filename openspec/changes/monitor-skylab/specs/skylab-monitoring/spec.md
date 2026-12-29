# skylab-monitoring Delta

## Purpose
Skylab is a standalone host outside the cluster. Prometheus asks it for metrics,
treats the answers as untrusted input, and alerts when the machine needs attention.

## ADDED Requirements

### Requirement: Untrusted metrics from Skylab
Prometheus SHALL request Skylab's metrics itself and follow no redirect from it.
It SHALL store only metrics and labels from an exact list, under the job
`skylab`, and SHALL limit the size of each answer. Skylab SHALL need no connection to the
homelab for monitoring.

#### Scenario: Redirect
- **WHEN** Skylab answers with a redirect to another address
- **THEN** Prometheus sends no request there

#### Scenario: Metric of another service
- **WHEN** Skylab's answer contains a metric that a homelab service or recording rule uses, or its own `job` label
- **THEN** Prometheus does not store that metric or label as sent

#### Scenario: Oversized answer
- **WHEN** an answer exceeds the limits
- **THEN** Prometheus stores none of its samples

### Requirement: Alerts for Skylab
Alertmanager SHALL receive a warning when Skylab gives no answer for an hour, its
root filesystem has less than 15 % free, T3 Code is not running, the last reported
backup is older than three days, a slice ran out of memory, a systemd unit
failed, its own metrics are missing or stale, it restarted three times in a day,
or it adds unusually many series. The alerts SHALL carry no label that Skylab
chooses.

#### Scenario: T3 Code stops
- **WHEN** T3 Code's service is not active for 15 minutes
- **THEN** an alert names T3 Code on Skylab

#### Scenario: Skylab is switched off briefly
- **WHEN** Skylab gives no answer for less than an hour
- **THEN** no new alert fires, except for repeated restarts

#### Scenario: Skylab stays off
- **WHEN** Skylab gives no answer for more than an hour
- **THEN** `SkylabDown` fires, and only the alerts for repeated restarts and for too many series may outlast the power-off, by at most a day

#### Scenario: Extra labels
- **WHEN** Skylab adds labels such as `severity` or `namespace` to its metrics
- **THEN** its alerts still fire with the labels that the homelab defines

#### Scenario: Failed scrapes in between
- **WHEN** Skylab adds unusually many series and lets some scrapes fail
- **THEN** the alert for too many series still fires

#### Scenario: Scrape job is lost
- **WHEN** a change removes or renames Skylab's job but leaves its alerts
- **THEN** `SkylabDown` fires

### Requirement: Missing targets of other services
Leaving Skylab out of the general alert for unreachable targets SHALL NOT change
that alert for any other job.

#### Scenario: Another target is down
- **WHEN** more than 10 % of another job's targets are down for ten minutes
- **THEN** `TargetDown` fires with that job's labels
