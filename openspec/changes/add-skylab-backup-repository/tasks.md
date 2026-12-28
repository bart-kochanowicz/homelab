# Tasks

Steps marked **[LIVE]** change live infrastructure. They need the owner's approval and run
after the merge.

## 1. Backup server on Houston

- [ ] 1.1 Add the role `skylab_backup`, off by default, with its checks of the SSD, the free space for both limits and a reserve, certificate, one bcrypt login named `skylab` and private credential files; verify with `ansible-playbook --syntax-check`, a test of the accepted and refused inputs, and tests that a run without its variables changes nothing and that `skylab_backup_state: absent` removes units and credentials
- [ ] 1.2 Add `restic-server-skylab.service` (design, decision 1); verify against REST-server 0.15.0 that a snapshot is stored, that deleting and overwriting fail, and that another login gets no access
- [ ] 1.3 Add the maintenance script, service and timer (decisions 2 and 3); verify with real restic: forged and future dates keep every good snapshot of 30 days, a damaged block stops pruning, an old newest snapshot fails, a stale lock does not block, a fresh lock fails the job and stays, the server runs again after a failure and after a timeout, starting the server ends a running maintenance, no success is logged while the server is down, uploads work after a prune at the limit, and an index forged during the check or before the prune cannot be uploaded
- [ ] 1.4 Add the role to `houston.yml` after `restic_server`; verify that a render of `restic_server` is unchanged

## 2. Network

- [ ] 2.1 Add the rule `skylab-backup` to `terraform/unifi/firewall.tf`; extend `least_privilege_access_matrix` and `admin_reaches_skylab_only_over_ssh` by exactly this rule; verify that both fail with another port, address or zone

## 3. Alert

- [ ] 3.1 Add `SkylabBackupUnhealthy` to the Loki rules; name it in the description of `LogRulesFailing`; verify with the pinned Loki: success, failure, retry, expired history and another host

## 4. Documentation and checks

- [ ] 4.1 Update `docs/backups.md` (retention, storage, restore, compromise), `docs/security-runbook.md`, `infra/ansible/README.md`, `system/logging/README.md`, both UniFi guides and the Purpose of both specs; verify that no document says that only cluster nodes reach the backup server
- [ ] 4.2 Run `make validate` and the `reviewer` subagent, and resolve the findings
- [ ] 4.3 Archive the change with `openspec-archive-change`; verify with `make check-openspec-archived`

## Workflow follow-up

- **[LIVE]** The owner creates both passwords and checks the free space on Houston's SSD.
- **[LIVE]** Review and apply the `unifi` plan: two policies to add, nothing else. The apply ends with the order error; move both above their denies and verify that a new plan is clean.
- **[LIVE]** Dry run, then run `houston.yml` with `--tags skylab_backup`. Verify that `restic-server.service` did not restart.
- **[LIVE]** From Skylab: `restic init`, a first backup, and a refused connection to TCP `8444`.
- **[LIVE]** Start maintenance by hand and verify that the alert clears. Restore a file into an empty directory.
