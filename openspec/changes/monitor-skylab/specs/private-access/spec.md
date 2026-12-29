# private-access Delta

## ADDED Requirements

### Requirement: Scoped metrics access to Skylab
The router SHALL admit connections from Servers to Skylab only from the reserved
address of the node that runs Prometheus, and only to the TCP port of Skylab's
metrics, with stateful replies.

#### Scenario: Prometheus asks for metrics
- **WHEN** Prometheus connects to Skylab's metrics port
- **THEN** the router allows the connection and its replies

#### Scenario: Another port on Skylab
- **WHEN** the same node connects to SSH or another port on Skylab
- **THEN** the router drops the connection

#### Scenario: Another server
- **WHEN** Houston or the control-plane node connects to Skylab's metrics port
- **THEN** the router drops the connection
