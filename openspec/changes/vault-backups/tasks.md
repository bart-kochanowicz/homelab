# Tasks

Steps marked **[live]** change running infrastructure and need the user's
approval at that moment.

## 1. Backup definition

- [x] 1.1 Add the Vault entry and its snapshot preparation to `system/backups/`; verify with new chart tests, and confirm that the four existing applications render byte for byte as before
- [x] 1.2 Test that the preparation script fails when sign-in, snapshot or inspection fails, and leaves no file for the archive container
- [x] 1.3 Add the `vault-backup` namespace and allow it in the `backups` and `platform` ArgoCD projects; verify with `make validate-kustomize`
- [x] 1.4 Allow the preparation pod to reach Vault and cluster DNS only; verify with rendered-policy tests for both directions

## 2. Vault access

- [x] 2.1 Add `scripts/vault-backup-access.sh`; verify with a test that the token never appears in arguments or output and that a second run succeeds
- [x] 2.2 Verify the script and preparation step against a disposable local Vault: the snapshot succeeds, and a secret read, a wrong service account and a wrong audience are refused
- [x] 2.3 Document the script, its rollback and signing key changes in `system/vault/README.md`; verify that each command matches the script

## 3. Houston repository

- [x] 3.1 Add the `vault-backup` user to the `restic_server` checks and `infra/ansible/README.md`; verify with the Ansible syntax check and existing role tests
- [x] 3.2 The user generates the repository credentials and seals them (`seal-secret` skill); verify that the file holds only `encryptedData` and `make validate-security` passes

## 4. Monitoring

- [x] 4.1 Add `vault-backup` to the backup alert rules and raise the dashboard's expected count to four; verify with new `promtool` cases for a failed, missing and stale Vault backup

## 5. Restore documentation

- [x] 5.1 Update `docs/backups.md` with the Vault source, network exception, share storage rules and isolated restore; verify by running the procedure with generated test data

## 6. Integration checks

- [ ] 6.1 Run `make validate` and the `reviewer` subagent; verify that both finish without open findings

## Workflow follow-up

Before merge:

- **[live]** The user runs `scripts/vault-backup-access.sh` with their own Vault token.
- **[live]** Run the Houston playbook with tag `restic_server`; confirm that an existing repository still accepts its credentials.
- Archive the change, run `make validate` again and merge after CI passes.

After merge:

- **[live]** Sync `network-policies`, then `backups`.
- **[live]** Run one Vault backup by hand; confirm that it succeeds and Vault stays unsealed.
- The user restores that snapshot in isolation and enters the unseal shares; confirm the original mounts and policies, then delete the copy.
- Next morning, confirm that the 03:00 backup succeeded and no backup alert is active.
