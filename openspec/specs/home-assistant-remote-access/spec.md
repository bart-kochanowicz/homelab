# home-assistant-remote-access Specification

## Purpose
Lets enrolled devices use Home Assistant from the internet without a VPN, while
everyone else is refused before a request reaches the home network.

## Requirements
### Requirement: Enrolled client certificate
The public edge SHALL refuse every proxied request in the zone unless it
presents a valid, unrevoked client certificate issued for a device that is
enrolled in the repository. No path, method, port or header SHALL bypass this
check.

#### Scenario: No certificate
- **WHEN** a client without a certificate requests any path on the remote hostname, including `/`, `/api/webhook/<id>` and `/api/image_proxy/<entity>`
- **THEN** the edge answers `403` and the request does not reach the tunnel

#### Scenario: Valid certificate that is not enrolled
- **WHEN** a client presents a certificate that the certificate authority issued but that belongs to no enrolled device
- **THEN** the edge answers `403`

#### Scenario: Unusual Host header or port
- **WHEN** a client without a certificate uses another Cloudflare HTTPS port or a Host header that includes a port
- **THEN** the edge answers `403`

#### Scenario: Nothing is enrolled
- **WHEN** the list of enrolled devices is empty
- **THEN** the edge refuses every request

#### Scenario: Enrolled phone
- **WHEN** an enrolled phone on mobile data without a VPN opens the remote hostname
- **THEN** Home Assistant loads and still requires its own login

### Requirement: Per-device enrolment and revocation
Each enrolled device SHALL have its own certificate and private key. Private
keys SHALL NOT be stored in the repository, Terraform state or the cluster.

#### Scenario: Lost phone
- **WHEN** the owner revokes a lost phone's certificate
- **THEN** the edge refuses that phone, and other enrolled devices keep working

### Requirement: Tunnel reaches only Home Assistant
The tunnel SHALL route only the remote hostname, and only to Home Assistant over
verified TLS. The connector SHALL be able to open connections only to cluster
DNS, Cloudflare's tunnel endpoints and Home Assistant's port.

#### Scenario: Another hostname
- **WHEN** a request for a hostname other than the remote hostname arrives through the tunnel
- **THEN** the connector answers `404`

#### Scenario: Compromised connector
- **WHEN** a process in the connector pod connects to another application, the Kubernetes API or a LAN device
- **THEN** Cilium drops the connection

### Requirement: Remote clients are not treated as local
Home Assistant SHALL see the internet client's public address for requests that
arrive through the tunnel. A forwarding header sent by the client SHALL NOT
change that address.

#### Scenario: Local-only webhook from the internet
- **WHEN** an enrolled device calls a `local_only` webhook through the remote hostname, with a forged `X-Forwarded-For` holding a private address
- **THEN** Home Assistant does not run the automation

### Requirement: No edge copies of Home Assistant data
The public edge SHALL NOT cache responses from the remote hostname.

#### Scenario: Door picture
- **WHEN** an enrolled phone loads the same door picture twice through the remote hostname
- **THEN** neither response is served from Cloudflare's cache

### Requirement: Local access does not depend on the tunnel
`https://ha.thecavespace.net` SHALL keep working for clients on the networks the
Home gateway accepts, without a client certificate, when the tunnel, Cloudflare
or the internet connection is down.

#### Scenario: Tunnel stopped
- **WHEN** the tunnel connector is not running and a Home client opens `https://ha.thecavespace.net`
- **THEN** Home Assistant loads through the Home gateway

### Requirement: Exposure and availability checks
A scheduled check outside the home network SHALL fail when the remote hostname
answers a request without a certificate with anything but the edge's refusal.
Monitoring SHALL alert when the tunnel has no active connection.

#### Scenario: Certificate rule removed
- **WHEN** the certificate rule is missing or disabled and the check runs
- **THEN** the check fails and the owner is notified

#### Scenario: Connector disconnected
- **WHEN** the connector has had no connection to Cloudflare for 10 minutes
- **THEN** Alertmanager sends a warning
