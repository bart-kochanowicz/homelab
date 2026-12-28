# application-backups Delta

## MODIFIED Requirements

### Requirement: Isolated credentials
Each repository SHALL have its own HTTP credentials and encryption password.
Those of an application repository SHALL be delivered to its namespace as a
SealedSecret.

#### Scenario: Compromised namespace
- **WHEN** one namespace's backup credentials leak
- **THEN** they grant no access to another application's repository

## ADDED Requirements

### Requirement: Append-only repository for Skylab
Houston SHALL store Skylab's backups through an append-only server process with
its own system user, directory, login and size limit. That process SHALL NOT be
able to read or write an application repository.

#### Scenario: Snapshot from Skylab
- **WHEN** Skylab sends a snapshot over TLS with its login
- **THEN** the snapshot is stored in the `skylab` repository

#### Scenario: Deletion through the server
- **WHEN** a client with Skylab's login deletes or overwrites stored backup data
- **THEN** the server refuses and the snapshot stays restorable

#### Scenario: Skylab's login on another repository
- **WHEN** Skylab's login is used for an application repository or on the applications' server
- **THEN** access is denied

#### Scenario: Skylab's limit is reached
- **WHEN** Skylab's repository reaches its size limit
- **THEN** its uploads fail, and application backups continue

### Requirement: Retention that forged snapshots cannot shorten
Houston SHALL prune Skylab's repository itself, and SHALL keep every snapshot of
the last 30 days, whatever a client with Skylab's credentials uploads. It SHALL
also keep one snapshot a month for three months. The server SHALL accept no
upload from the start of the check until pruning has ended.

#### Scenario: Forged dates
- **WHEN** the repository also contains snapshots with forged times, future ones included, and pruning runs
- **THEN** every snapshot taken in the last 30 days remains

#### Scenario: Forged files during maintenance
- **WHEN** a client tries to upload an index that lists stored data in another place while the check or pruning runs
- **THEN** the upload fails, and every good snapshot stays restorable

#### Scenario: Server started during maintenance
- **WHEN** an operator or Ansible starts the server while the check or pruning runs
- **THEN** the maintenance ends as failed, and the two never run together

#### Scenario: Space after pruning
- **WHEN** pruning frees space below the size limit
- **THEN** the server accepts new snapshots without manual action

### Requirement: Verified Skylab repository
A weekly job on Houston SHALL verify every stored data block before it prunes,
and SHALL fail when the newest snapshot is older than three days. The process
that reads the repository SHALL have no network access.

#### Scenario: Damaged data
- **WHEN** a stored block does not match its checksum
- **THEN** the job fails and deletes nothing

#### Scenario: Interrupted backup
- **WHEN** Skylab lost power during a backup and left a stale lock
- **THEN** the next weekly job completes without manual action

#### Scenario: Backup still running
- **WHEN** a backup holds a fresh lock when the job starts
- **THEN** the job fails, deletes nothing and leaves the lock

#### Scenario: Server after a failed job
- **WHEN** the job fails at any step or exceeds its time limit
- **THEN** the server runs again and accepts backups

#### Scenario: Skylab stopped sending backups
- **WHEN** the newest snapshot not dated in the future is older than three days
- **THEN** the job fails

#### Scenario: Alert
- **WHEN** the job fails without a later success, or has not succeeded for eight days
- **THEN** Alertmanager sends an alert that names Skylab's backup
