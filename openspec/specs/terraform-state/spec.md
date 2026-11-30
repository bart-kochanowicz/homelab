# terraform-state Specification

## Purpose
Terraform manages UniFi, Cloudflare and Crafty from separate roots with remote
state in Garage. Changes reach infrastructure only through a reviewed plan.

## Requirements
### Requirement: Separate roots with remote state
Each deployable root SHALL live in `terraform/<name>/` with its own Garage
state key; reusable modules SHALL live in `terraform/modules/` without backends.

#### Scenario: New root
- **WHEN** a change adds Terraform configuration directly in `terraform/`
- **THEN** `make validate` fails

### Requirement: Reviewed applies
Infrastructure changes SHALL be applied only from a saved plan that an
operator reviewed and approved in GitHub Actions.

#### Scenario: Change merges
- **WHEN** a Terraform change merges and validation passes
- **THEN** Houston creates a plan, and nothing is applied until an operator approves that plan

#### Scenario: Local session
- **WHEN** an operator runs Terraform locally
- **THEN** it uses read-only Garage access and can plan but not apply

### Requirement: Serialized operations
Terraform operations SHALL hold Houston's shared lock, because Garage has no
native S3 locking.

#### Scenario: Concurrent plan
- **WHEN** a local plan session is open
- **THEN** an automation run waits for the lock

### Requirement: Pinned providers
Provider lock files SHALL be tracked, and validation SHALL initialize roots
with `-lockfile=readonly`.

#### Scenario: Provider drift
- **WHEN** a provider version differs from the lock file
- **THEN** initialization fails instead of updating the lock

### Requirement: State backups
Terraform state SHALL be backed up to private Cloudflare R2 storage with a
tested restore.

#### Scenario: Lost Garage state
- **WHEN** Houston's state is lost
- **THEN** state can be restored from R2 following `terraform/R2_BACKUP.md`

### Requirement: Read-only plan UI
The Semaphore plan UI SHALL run Terraform for `cloudflare` and `unifi` only on
Houston, with credentials that can read state and providers but cannot change
them. The Semaphore server SHALL hold no provider or Garage credentials, and
`crafty` SHALL have no Semaphore template.

#### Scenario: Plan from the UI
- **WHEN** an operator runs `plan-cloudflare` or `plan-unifi`
- **THEN** the plan runs on Houston's Semaphore runner and matches the Actions plan for the same commit

#### Scenario: Apply from the UI
- **WHEN** an operator confirms Apply on a Semaphore plan with changes
- **THEN** the first provider or state write fails with an authorization error
- **AND** the Garage state object and its serial are unchanged

#### Scenario: Server compromise
- **WHEN** the Semaphore pod's secrets and database are read
- **THEN** they hold no Garage, Cloudflare or UniFi credential and no Terraform input variable values
- **AND** Semaphore environments refer to provider inputs only by their path on Houston

#### Scenario: Write-capable key in the runner environment
- **WHEN** the runner's Garage key has write, owner or bucket-creation permission
- **THEN** the Ansible run that manages the key removes it before saving the key's credentials
- **AND** the run fails without saving them if the key can still write afterwards

### Requirement: Plan UI shares the Terraform lock
Semaphore Terraform tasks SHALL run through Houston's locking Terraform
command, one task at a time.

#### Scenario: Plan during an Actions apply
- **WHEN** a Semaphore plan starts while an Actions job holds the shared lock
- **THEN** the plan waits for the lock instead of reading state concurrently

#### Scenario: Runner offline
- **WHEN** the Houston runner is stopped or unregistered and an operator starts a task
- **THEN** the task waits in the queue instead of running in the Semaphore pod
- **AND** the pod has no credentials and no egress beyond DNS, so a task run there could not reach Garage or a provider
