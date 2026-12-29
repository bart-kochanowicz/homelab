# private-access Delta

## ADDED Requirements

### Requirement: Scoped backup access from Skylab
The router SHALL admit connections from Home to Houston only from Skylab's
reserved address to the TCP port of Skylab's backup server, with stateful
replies. The access that every Home device has to applications in Servers SHALL
not change.

#### Scenario: Backup connection
- **WHEN** Skylab connects to its backup server on Houston
- **THEN** the router allows the connection and its replies

#### Scenario: Another port on Houston
- **WHEN** Skylab connects to another port on Houston, including the applications' backup server
- **THEN** the router drops the connection

#### Scenario: Another Home device
- **WHEN** a Home device with another address connects to Skylab's backup server
- **THEN** the router drops the connection
