# Design

## Context

See proposal.md for motivation. Constraints that shape the approach:

- `system/backups/` renders one K8up setup per application, but its preparation
  step copies SQLite databases from a mounted volume. Vault has neither SQLite
  nor a volume that is safe to copy while it runs.
- Vault has no route to the Kubernetes API, and its chart disables the
  token review permission.
- For each backed-up namespace, K8up binds its job account to a role that may
  execute commands in every pod there, and restores that binding when changed.
- The `vault` namespace denies all traffic by default and enforces the
  `restricted` Pod Security level.
- Vault is unsealed by hand after every restart.

The sign-in, policy, snapshot and restore steps below were tried in local
containers with the deployed Vault image (2.2.3) and generated test keys. The
K8up and network parts were not.

## Goals / Non-Goals

**Goals:**

- Reuse the existing schedule, repository, check and alert mechanism.
- Leave the running Vault server and its volumes untouched.

**Non-Goals:**

- Automatic unsealing, a second Vault server or an offsite copy.
- Backing up audit logs.
- Restoring over the running Vault. That stays a separate, explicitly approved
  operation.

## Decisions

### Take the snapshot through Vault's API

The preparation container uses the deployed Vault image. It signs in, runs
`vault operator raft snapshot save`, then `inspect`, and writes the file to a
temporary volume. The existing `archive` container serves it to K8up as
`vault.snap`. In the trial, `inspect` rejected a truncated file.

*Alternative:* copy the Raft files from the volume. Rejected: copying them while
Vault writes can give an unusable copy.

### Run in a separate namespace

The preparation pod, jobs, schedule and repository credentials live in
`vault-backup`, with default-deny networking and the `restricted` level.

*Alternative:* run in `vault`, like the applications. Rejected: the K8up job
account could then execute commands in `vault-0` and read its files or stop it.

### Sign in with JWT auth and a fixed public key

A separate JWT auth mount, `kubernetes-backup`, holds the cluster's public
signing key. The pod mounts a projected service account token with audience
`vault` and a 10-minute lifetime. The role `raft-snapshot` accepts only issuer
`https://kubernetes.default.svc`, that audience and the subject
`system:serviceaccount:vault-backup:backup-reader`. It issues a five-minute batch token
without the `default` policy. The only policy is `read` on
`sys/storage/raft/snapshot`.

*Alternatives:*

- Vault's Kubernetes auth method: needs a route from Vault to the Kubernetes API
  and cluster-wide token review rights.
- A static Vault token in a SealedSecret: does not expire on its own schedule,
  must be rotated, and could be reused from elsewhere.

### Configure Vault with a script the user runs

`scripts/vault-backup-access.sh` reads the cluster's public key, asks for a Vault
token through a hidden prompt, and writes the mount, policy and role. It passes
the token through standard input, so it does not appear in process arguments or
files. It can be run again after a signing key change.

*Alternative:* manage Vault with Terraform. Rejected for one role: it would need
a new state, a stored admin credential and a route from the runner to Vault.

### Extend the backup chart

The chart gains a `vault` entry with its own preparation step and shares the
schedule, job, check, CA and job network policy with the applications. The four
existing applications must render exactly as before.

### Open one network path

The Vault preparation pod may reach cluster DNS and Vault on port 8200. Vault
accepts that pod in addition to the private gateway. The pod connects to
`vault.vault.svc` and verifies the certificate as `vault.thecavespace.net`.

### Reuse the alerts

`vault-backup` joins the namespace lists of the failed, missing, stale and stuck backup
rules, and the dashboard's expected number of daily backups rises from three to
four. No separate "Vault is sealed" alert is added; the daily backup reveals a
sealed Vault within a day.

### Inspect restored copies with a temporary root token

The rehearsal starts a container without network access, initializes it with
throwaway keys, restores the snapshot with `-force`, and unseals it with the
original shares, which only the user enters. The original sign-in methods do not
work without a network, so the user creates a root token inside the copy. Vault 2
blocks this by default. The copy's configuration, and only the copy's, sets
`enable_unauthenticated_access = ["generate-root"]`. The copy also needs a
writable `/vault/audit`.

## Risks / Trade-offs

- [A snapshot together with enough unseal shares opens every secret] → Shares
  never go to Houston, the worker or the cluster. The documentation says so.
- [Deleted or rotated secrets remain in old snapshots for up to about three
  months] → Documented; rotate a leaked secret at its source.
- [Changing the cluster's signing key stops sign-in] → The backup fails and
  alerts; run the setup script again.
- [Vault stays sealed at 03:00] → No backup that day, and an alert. The previous
  snapshots remain.
- [The dashboard backup age is empty until Vault's first backup] → Run the first
  backup right after the sync.
- [Houston is lost] → Backups and the Terraform state on it are lost together, as
  today. An offsite copy is a separate change.

## Migration Plan

1. Prepare the repository credentials and commit the SealedSecret in the pull
   request.
2. The user runs the setup script against the running Vault.
3. Apply the `restic_server` role to Houston while no backup is running.
4. Merge. ArgoCD updates the project, alerts and dashboard by itself.
5. Sync `network-policies`, then `backups`.
6. Run one backup by hand, restore it in isolation, and check the alerts.

The missing-backup alert waits 24 hours, so steps 4 to 6 should happen on the
same day.

**Rollback:** remove the `vault` entry and network rules, sync `backups` with
pruning and `network-policies`, then disable the auth mount, delete the policy
and delete the `vault-backup` namespace by hand. Vault's data is not involved. Keep the repository on Houston.

**Recovery after losing Vault's volume:** restoring into a new production server
replaces its entire contents, needs the original unseal shares and explicit
approval, and loses changes made after the snapshot (up to a day, or longer if
backups were failing).
