# outage-alarm Specification

## Purpose
Tells the operator when the homelab's own alerting goes silent, using a service
that does not depend on the house's power, network or cluster.

## Requirements

### Requirement: Alarm on silence
A service outside the house SHALL email the operator within ten minutes of the
last signal from the cluster's alerting. It SHALL send one email for each
silence and repeat it once a day while the silence lasts.

#### Scenario: Worker loses its network
- **WHEN** the node running Alertmanager loses its network
- **THEN** an alarm email arrives within ten minutes of the last signal

#### Scenario: Prometheus stops
- **WHEN** Prometheus stops while Alertmanager keeps running
- **THEN** signals stop once the Watchdog alert expires
- **AND** an alarm email arrives within ten minutes of the last signal

#### Scenario: Long outage
- **WHEN** the silence lasts several hours
- **THEN** no further email is sent until 24 hours after the previous one

#### Scenario: Short interruption
- **WHEN** signals return within four minutes
- **THEN** no email is sent

### Requirement: Recovery notice
The service SHALL email the operator when signals return after an alarm,
stating how long the silence lasted.

#### Scenario: Cluster recovers
- **WHEN** a signal arrives after an alarm email was sent
- **THEN** one recovery email with the length of the silence is sent

### Requirement: Failed alarm emails are retried
The service SHALL treat an alarm as sent only after the email provider accepts
it, and SHALL retry a rejected or timed-out email every minute.

#### Scenario: Email provider is unavailable
- **WHEN** the provider rejects an alarm email
- **THEN** the service tries again a minute later
- **AND** the alarm is not marked as sent

### Requirement: Supervised alarm path
The service SHALL send a test email weekly. It SHALL answer signals with an
error while its silence check is not running or its latest email was not
accepted. Monitoring SHALL raise an alert on those errors.

#### Scenario: Email stops working
- **WHEN** the provider rejects the weekly test email
- **THEN** signals are answered with an error until an email is accepted
- **AND** monitoring raises an alert about failed notifications

#### Scenario: Silence check stops running
- **WHEN** the service has not checked for silence for ten minutes
- **THEN** signals are answered with an error
- **AND** monitoring raises an alert about failed notifications

### Requirement: Authenticated signals
The service SHALL accept a signal only with the shared secret token, and SHALL
NOT reveal its state to other callers. The token and the recipient's address
SHALL NOT appear in the repository or in the service's logs.

#### Scenario: Forged signal
- **WHEN** a request arrives without the correct token
- **THEN** it is refused
- **AND** the time of the last signal does not change

### Requirement: No path into the house
The service SHALL only receive requests from the cluster and send email. It
SHALL have no route or hostname in the `thecavespace.net` zone, no tunnel
binding and no homelab credentials other than the shared token.

#### Scenario: Compromised service
- **WHEN** an attacker controls the service
- **THEN** they can suppress or forge its emails
- **AND** they gain no connection to a homelab endpoint
