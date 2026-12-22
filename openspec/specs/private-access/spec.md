# private-access Specification

## Purpose
Homelab endpoints stay on private networks. Clients reach applications
only through UniFi private DNS and the Envoy private gateways, from the VLANs
and VPN that each gateway allows. Home Assistant's remote hostname is the only
exception, under the `home-assistant-remote-access` capability.

## Requirements
### Requirement: No public exposure
Application endpoints SHALL have no public DNS record, Cloudflare Tunnel route
or WAN port forward. The only exception is Home Assistant's remote hostname,
`ha-remote.thecavespace.net`, under the `home-assistant-remote-access`
capability.

#### Scenario: Public request
- **WHEN** a client on the internet resolves or connects to an application hostname other than the Home Assistant remote hostname
- **THEN** no public record or forwarded port leads to the cluster

#### Scenario: New application
- **WHEN** a change adds an application hostname
- **THEN** the hostname is a UniFi private DNS record under `thecavespace.net`
- **AND** Cloudflare DNS gains no record for it

#### Scenario: Private Home Assistant hostname
- **WHEN** a client on the internet resolves `ha.thecavespace.net`
- **THEN** Cloudflare DNS returns no record for it

### Requirement: Gateway source restrictions
The Home gateway SHALL accept clients from the Home, Admin and WireGuard
networks. The Admin gateway SHALL accept clients from the Admin and WireGuard
networks, plus the narrow exceptions its SecurityPolicy names.

#### Scenario: IoT client opens an admin panel
- **WHEN** a client on the IoT VLAN requests an Admin gateway hostname
- **THEN** the gateway denies the request

#### Scenario: Houston calls the Crafty API
- **WHEN** Houston requests a path under `/api/v2/servers` on the Crafty hostname
- **THEN** the gateway allows it, and denies Houston every other Crafty path

#### Scenario: Houston's Semaphore runner polls the server
- **WHEN** Houston requests a Semaphore runner API path on the Semaphore hostname
- **THEN** the gateway allows it, and denies Houston the Semaphore UI, login and every other Semaphore API path

#### Scenario: Houston opens another admin hostname
- **WHEN** Houston requests any Admin gateway hostname other than Crafty and Semaphore
- **THEN** the gateway denies the request

### Requirement: Default-deny pod networking
Each application namespace whose workloads accept connections SHALL deny
ingress and egress by default and allow only the ports and peers its workload
needs.

#### Scenario: Unlisted peer
- **WHEN** a pod connects to an application port that no policy allows for it
- **THEN** Cilium drops the connection

### Requirement: Encrypted backends
Gateways SHALL terminate TLS with cert-manager certificates and connect to
backends over verified TLS where the backend supports it.

#### Scenario: Backend certificate rotation
- **WHEN** cert-manager renews a backend certificate
- **THEN** the gateway keeps verifying the backend without a manual change

### Requirement: Default-deny ingress for monitoring and Argo CD
The `monitoring` and `argocd` namespaces SHALL deny ingress by default. Each
monitoring workload SHALL admit only the peers and ports it serves. Argo CD
components SHALL admit only Argo CD components of the same namespace and the
clients named for the server and the application controller's metrics.

#### Scenario: Another namespace calls Alertmanager
- **WHEN** a pod outside `monitoring` connects to Alertmanager's API
- **THEN** Cilium drops the connection

#### Scenario: Alert delivery and dashboards keep working
- **WHEN** Prometheus or Loki sends alerts to Alertmanager, or Grafana queries Prometheus or Alertmanager
- **THEN** the connection is allowed

#### Scenario: Outside workload calls an Argo CD component
- **WHEN** a pod outside the `argocd` namespace connects to the repo-server, Redis or Dex
- **THEN** Cilium drops the connection

#### Scenario: Argo CD components talk to each other
- **WHEN** an Argo CD component connects to another Argo CD component in the `argocd` namespace
- **THEN** the connection is allowed

#### Scenario: Prometheus scrapes the platform
- **WHEN** Prometheus scrapes a metrics port of a monitoring workload or the Argo CD application controller
- **THEN** the connection is allowed

### Requirement: Node-local traffic follows pod policy
Cilium SHALL apply pod ingress policy to traffic from the node's own network
stack, including host-network pods. A pod with an ingress policy SHALL admit
that traffic only on its kubelet probe ports and on the ports of named
node-local clients: Mosquitto's MQTT port and Alloy's Talos log intake. On a
plain-HTTP port that also serves an unauthenticated API, it SHALL admit only
`GET` requests to the probe paths.

#### Scenario: Home Assistant on the same node calls Alertmanager
- **WHEN** Home Assistant, on the host network of the node that runs Alertmanager, sends `POST /api/v2/silences`
- **THEN** the request is denied

#### Scenario: Home Assistant on the same node calls the Argo CD repo-server
- **WHEN** Home Assistant connects to the repo-server's gRPC port on its node
- **THEN** Cilium drops the connection

#### Scenario: Named node-local clients
- **WHEN** Home Assistant publishes to Mosquitto, or a Talos node ships its logs to Alloy
- **THEN** the connection is allowed

#### Scenario: Kubelet probes
- **WHEN** the kubelet probes a pod that has an ingress policy
- **THEN** the probe reaches the pod and passes
