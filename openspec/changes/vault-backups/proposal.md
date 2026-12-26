# Proposal

## Why

Vault keeps its data on one local disk of one worker, and nothing backs it up.
The only copy is a snapshot taken by hand. A failed disk or a failed Kubernetes
upgrade would lose every change made since then.

## What Changes

- Vault gets a daily Raft snapshot at 03:00, stored in its own encrypted
  repository on Houston with the same retention and weekly data check as the
  other daily backups.
- The backup runs in its own `vault-backup` namespace, so the backup operator
  gains no rights over the Vault server.
- A dedicated Vault role lets the backup pod take snapshots and nothing else.
  The pod signs in with a short-lived Kubernetes token; no Vault token is stored.
- Existing backup alerts cover Vault. A sealed Vault fails its backup, so it
  also raises an alert.
- Documentation gains the setup command, an isolated restore procedure and the
  rules for storing unseal shares.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `application-backups`: scheduled backups also cover Vault; new requirements
  for Vault snapshots, snapshot-only access and isolated Vault restores.

## Impact

**Affected files:** `system/backups/`, `system/network-policies/vault.yaml`,
`system/argocd/projects.yaml`, `system/app-namespaces/`, `system/monitoring/` (alerts and the backup age
panel), `infra/ansible/roles/restic_server/`, a setup script in `scripts/`,
their tests and documentation.

**Blast radius:** the Vault StatefulSet, volumes and configuration file stay
unchanged, and Vault does not restart, so it does not need unsealing. Vault
gains one auth mount, one policy and one role. K8up gives its job account command
execution in the namespace it backs up; that namespace is `vault-backup`, not
`vault`. The new Houston repository user
restarts the REST server, which briefly interrupts access for all backups. The
Vault network policy gains one inbound source.

**Reversible:** yes. Removing the schedule, network rules, Vault auth mount and
policy restores the current state. Snapshots on Houston stay until someone
deletes them on purpose.

**Deployment paths:**

| Path | How |
| --- | --- |
| Vault auth mount, policy and role | User runs the setup script with their own Vault token |
| Houston repository user | Ansible run, tag `restic_server` |
| Namespace, ArgoCD project destinations, alerts, dashboard | Automatic sync after merge |
| `network-policies` | Manual ArgoCD sync |
| `backups` | Manual ArgoCD sync, after all of the above |

No Terraform apply or bootstrap run is needed.
