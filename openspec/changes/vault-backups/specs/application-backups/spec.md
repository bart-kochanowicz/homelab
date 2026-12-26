# Spec Delta

## ADDED Requirements

### Requirement: Vault snapshots
A daily schedule SHALL store a Vault Raft snapshot in Vault's own restic
repository on Houston. Preparation SHALL fail when Vault is sealed or
unreachable, or when the snapshot cannot be read back in full.

#### Scenario: Unsealed Vault
- **WHEN** the schedule runs while Vault is unsealed
- **THEN** a readable Raft snapshot reaches Houston
- **AND** Vault keeps running and stays unsealed

#### Scenario: Sealed Vault
- **WHEN** the schedule runs while Vault stays sealed
- **THEN** no snapshot is stored
- **AND** Alertmanager sends a backup alert naming the `vault-backup` namespace

### Requirement: Snapshot-only Vault access
The Vault backup SHALL sign in with an expiring Kubernetes service account token
issued for Vault. Its Vault role SHALL allow only reading a Raft snapshot, and
no Vault token or unseal share SHALL be stored in Git, the cluster or on Houston
for backups.

#### Scenario: Backup role reads a secret
- **WHEN** a token issued to the backup role requests a stored secret, a policy or an auth method
- **THEN** Vault denies the request

#### Scenario: Another workload signs in
- **WHEN** a token of a different service account or for a different audience is used to sign in
- **THEN** Vault rejects the login

#### Scenario: Backup operator access to the server
- **WHEN** the backup job's service account asks to execute commands in the `vault` namespace
- **THEN** the Kubernetes API denies the request

#### Scenario: Backup pod network access
- **WHEN** the Vault preparation pod opens a connection
- **THEN** network policy allows only cluster DNS and the Vault listener

### Requirement: Isolated Vault restores
A Vault snapshot SHALL be tested in a temporary instance without network access,
opened with the original unseal shares. The procedure SHALL remove the instance
and its files afterwards.

#### Scenario: Restore rehearsal
- **WHEN** an operator follows the restore procedure in `docs/backups.md`
- **THEN** the temporary instance unseals with the original shares and lists the original mounts and policies
- **AND** the running Vault is not contacted or changed

## MODIFIED Requirements

### Requirement: Scheduled backups
Each application listed in `system/backups/values.yaml`, and Vault, SHALL have a
K8up schedule writing to its own restic repository on Houston, named after its
namespace.

#### Scenario: Scheduled backup
- **WHEN** an application's schedule runs
- **THEN** a snapshot with its SQLite database copies and a `files.tar` archive of the remaining files reaches Houston
- **AND** the application keeps running

#### Scenario: Separate Vault repository
- **WHEN** the Vault schedule runs
- **THEN** its snapshot is written only to the `vault-backup` repository
