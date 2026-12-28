# Proposal

## Why

Skylab keeps the agents' unpushed branches, uncommitted worktrees and threads on one SSD. Its own change `add-backup` (bart-kochanowicz/skylab#64) sends them to Houston as encrypted restic snapshots, but Houston has no repository for it and the router drops the connection (#318).

Skylab runs code that nobody has read. A login on the existing server would let a compromised Skylab delete its own history and use up the storage limit that all application backups share.

## What Changes

- **A second REST-server instance on Houston, for Skylab only.** It runs append-only on TCP `8445`, with its own system user, directory, login and size limit. The instance for the applications, its five logins and its allowed addresses do not change, and it is not restarted.
- **Weekly maintenance on Houston.** A local systemd job stops Skylab's server, checks every stored block, prunes, and starts the server again. It fails when the newest snapshot is too old.
- **Retention that forged dates cannot defeat:** every snapshot of the last 30 days, then one a month for three months. #318 proposes 7 daily, 4 weekly and 3 monthly; in a test, forged snapshots made those rules delete every good one.
- **One router rule:** Skylab's reserved address to Houston on TCP `8445`, with stateful replies.
- **An alert** when maintenance fails or has not succeeded for eight days.
- **Documentation** of setup, restore and what to do after a compromise.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `application-backups`: adds Skylab's append-only repository, its retention, checks and alert. The rule about credentials in SealedSecrets now names application repositories, because Skylab is outside the cluster.
- `private-access`: adds the only connection that Skylab may open to Houston.

## Impact

- **Code:** new Ansible role `skylab_backup`, `terraform/unifi/firewall.tf` and its tests, `system/logging` rules and their tests, `docs/backups.md`, `docs/security-runbook.md`, `infra/ansible/README.md`, `infra/unifi/README.md`, `terraform/unifi/README.md`.
- **Blast radius:** Houston's SSD space and one new listener there; one allow rule and its reply between Home and Servers. Garage, Terraform state and the application backups share the SSD, so the size limit matters.
- **Reversible:** yes. Remove the service through the role, then the rule and the alert. The stored snapshots stay until someone deletes them.
- **Deployment paths:** the `unifi` Terraform plan and apply, then moving the two new policies above their denies in UniFi; an Ansible run with `--tags skylab_backup`; the automatic ArgoCD sync of `logging`. All of them need the owner's approval.
- **The owner** creates the HTTP password and the repository password. Neither enters Git.
- **Out of scope:** the client on Skylab, a copy outside the house, and append-only mode for the applications, because K8up prunes through the server.
