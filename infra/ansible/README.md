# Houston

`houston-01` is a Dell Wyse 3040 running Debian 13. Debian boots from eMMC;
Garage, Terraform workspaces and the private Actions runner use the ext4 SSD
labelled `houston-data`, mounted at `/srv/terraform`.

| Role | Configuration |
| --- | --- |
| `common` | Warsaw timezone, NTP, security updates and journald limits |
| `alloy` | Journal forwarding to Loki; collector state on the SSD |
| `storage` | SSD mount, scheduled TRIM and private Talos recovery directory |
| `garage` | Garage, `terraform-state` bucket and S3 credentials |
| `terraform_cli` | Terraform, shared lock and backup tools |
| `restic_server` | Private TLS endpoint for encrypted application backup repositories |
| `talos_backup` | Opt-in weekly Talos/etcd capture, encrypted read-back checks and systemd timer |
| `github_runner` | Private runner and its systemd service |

## Configure the host

The controller uses its `houston-01` SSH alias and the inventory's `capcom` user.
The playbook checks the disk label, filesystem and mounted UUID before each role;
it does not format disks.

```bash
cd infra/ansible
ansible-galaxy collection install -r requirements.yml
ansible-playbook playbooks/houston.yml --syntax-check
ansible-playbook playbooks/houston.yml --check --diff --ask-become-pass
ansible-playbook playbooks/houston.yml --ask-become-pass
```

Tags match the role names; `--tags always` runs only the disk checks. On a fresh
host, check mode skips tasks that need downloaded binaries or generated secrets.
Open a new SSH session after group changes. Apply runner service changes while
no job is running. Downloads for Garage, Terraform and the runner use pinned checksums.

## Garage and files

Garage runs as `garage-svc`, using `/etc/garage.toml` and
`/srv/terraform/garage`. S3 listens on `127.0.0.1:3900`; RPC uses
`127.0.0.1:3901`. The service requires the SSD and starts at boot.
Credentials are generated once in `s3-bootstrap.env`, mode `600`, owned by root.

`playbooks/local-plan.yml` creates the read-only `cavespace-local-plan` S3 key.
Its profile is stored in `/srv/terraform/workspaces/garage-readonly.credentials`,
mode `600`, owned by `capcom`. See [local plans](../../terraform/LOCAL_PLAN.md).
The playbook uses the `garage` role's `tasks/reader.yml`, which fails before saving
a profile whose key can write, own or create buckets.

| Path under `/srv/terraform` | Purpose / permissions |
| --- | --- |
| `garage` | Garage objects, metadata and service credentials |
| `workspaces` | Operator checkouts, `700 capcom:capcom` |
| `runner/{home,work,tmp,app-<version>}` | Private runner files |
| `backups/talos` | Encrypted Talos recovery repository over SFTP, `700 capcom:capcom` |
| `backups/restic` | Encrypted application repositories, `700 restic-svc:restic-svc` |
| `talos-backup` | Private capture staging, cache and last verified snapshot ID, `700 capcom:capcom` |
| `backup-staging` | Per-operation directories, `1770 root:terraform-ops` |
| `tools` | Root-owned executables and release archives |

Garage has one local data copy. [R2 backups](../../terraform/R2_BACKUP.md) provide
state recovery. Successful backups remove staging; failures retain private files
for diagnosis and recovery.

```bash
systemctl is-active garage.service
sudo -u garage-svc garage status
sudo -u garage-svc garage bucket info terraform-state
```

Garage 2.5 and newer cannot be downgraded. Before raising `garage_version`:

1. Check that no Terraform job or local plan is running; the restart does not take
   the shared lock.
2. Take a [production snapshot](../../terraform/R2_BACKUP.md#production-snapshot) of
   every root.
3. Stop Garage, copy its files and apply only this role:

   ```bash
   sudo systemctl stop garage.service
   sudo cp -a /srv/terraform/garage "/srv/terraform/garage-before-$(date +%F)"
   ```

   ```bash
   ansible-playbook playbooks/houston.yml --tags garage --ask-become-pass
   ```

To go back, stop Garage, restore the copy and apply the previous version. Remove the
copy after the next successful apply and its R2 backup.

## Terraform and locking

`/usr/local/bin/terraform` requires the SSD and holds `flock` on
`/run/houston-terraform/operation.lock` for each command. `capcom` and
`runner-svc` share access through `terraform-ops`. Ansible preserves the lock
inode; systemd-tmpfiles creates it at boot.

Garage does not support native S3 locking, so backend `use_lockfile` is false.
Use `/usr/local/bin/terraform` for host commands; the versioned binary bypasses
the shared lock. Local plans hold it through SSH. The wrapper locks individual
commands, not an entire workflow. Inspect `lslocks` and processes if a command
waits; deleting the lock file breaks coordination.

Update the Ansible Terraform version/checksums, the `aqua.yaml` pin and
`required_version` together. Plans fail while Houston and `main` have different
versions, so apply the `terraform_cli` role from the pull request's branch just
before merging it.

## Actions runner

The runner belongs to private
[`bart-kochanowicz/homelab-automation`](https://github.com/bart-kochanowicz/homelab-automation).
It runs as `runner-svc` without sudo, with labels `houston,terraform`. Automatic
runner updates are disabled. Public CI uses GitHub-hosted runners.
`github-runner.service` uses packaged `runsvc.sh` and requires the SSD;
registration identity files have mode `600`.

New registrations need a short-lived Linux/x64 token from the private repository's
**Settings → Actions → Runners → New self-hosted runner**:

```bash
set +x
printf 'GitHub runner registration token: '
read -r -s GITHUB_RUNNER_REGISTRATION_TOKEN
printf '\n'
export GITHUB_RUNNER_REGISTRATION_TOKEN
ansible-playbook playbooks/houston.yml --tags github_runner --ask-become-pass
unset GITHUB_RUNNER_REGISTRATION_TOKEN
```

Existing registrations need no token. Check `github-runner.service` and the
runner's online status in GitHub if registration is incomplete.

GitHub rejects outdated runners; [update within 63 days](https://docs.github.com/en/actions/reference/runners/self-hosted-runners#runner-software-updates-on-self-hosted-runners)
of a newer release. After that the service exits cleanly, so systemd does not
restart it, Terraform jobs stay queued and the journal says
`Runner version ... is deprecated and cannot receive messages`.
[`ActionsRunnerOffline`](../../system/logging/README.md) then sends an email. Check the
installed version's `runtime_deprecates_at`:

```bash
gh api repos/bart-kochanowicz/homelab-automation/actions/runners/deprecations/<version>
```

To change the version:

1. Update `github_runner_version` and both checksums in
   [houston-01.yml](inventory/host_vars/houston-01.yml). The
   archive checksum is in the release notes; the binary one is the SHA-256 of
   `bin/Runner.Listener` in that archive.
2. When no job is running, stop and unregister the old runner on Houston. Enter a
   removal token from the runner's **Remove** dialog in GitHub; it is not the
   registration token. If the old version is already rejected, remove `houston-01`
   in that dialog instead.

   ```bash
   sudo systemctl stop github-runner.service
   sudo -u runner-svc env HOME=/srv/terraform/runner/home TMPDIR=/srv/terraform/runner/tmp \
     bash -c 'cd /srv/terraform/runner/app-<old-version> && ./config.sh remove'
   ```

3. Apply the role with a new registration token, as above. Registration fails
   while GitHub still lists a runner named `houston-01`.

## Application backup storage

The opt-in `restic_server` role installs checksum-pinned REST-server.
It listens on `10.0.70.10:8444` with TLS 1.3 and bcrypt authentication; systemd
allows connections only from the two cluster nodes and Houston itself. Private
repositories isolate the `home-assistant`, `n8n`, `monitoring`, `crafty-controller`
and `vault-backup` users. A native
90 GiB limit covers **all repositories combined**, leaving SSD space for Garage.
K8up manages backup scheduling, retention and checks in Kubernetes; Houston needs
no Kubernetes credentials. Retention requires deletion, so append-only is disabled.

Supply absolute paths in an ignored mode-600 `.secrets/houston-restic.yml`:

```yaml
restic_server_enabled: true
restic_server_certificate_source: /absolute/private/path/server.crt
restic_server_private_key_source: /absolute/private/path/server.key
restic_server_htpasswd_source: /absolute/private/path/htpasswd
```

The key and htpasswd files must have mode `600`. The certificate must cover
`10.0.70.10` and `127.0.0.1` (SSH restores); distribute its trusted CA to the backup clients.
From the repository root:

```bash
ANSIBLE_CONFIG=infra/ansible/ansible.cfg ansible-playbook \
  infra/ansible/playbooks/houston.yml --tags restic_server --ask-become-pass \
  -e @.secrets/houston-restic.yml
ssh houston-01 'systemctl status restic-server.service'
```

Talos/etcd recovery copies use a separate encrypted repository. The opt-in
`talos_backup` role writes it locally from a weekly systemd service; SSH/SFTP
provides recovery access from another computer. After a verified capture, retention
keeps the last 30 days and the latest copy, then prunes unused data. See
[setup, capture and recovery](../../docs/talos-etcd-recovery.md).

## Recovery

A lost host is rebuilt through Ansible, then matching Terraform state is restored
from R2. Update private Actions secrets if Garage keys change. Failed downloads
can be retried by applying the affected role.

Before decommissioning Houston, preserve Garage data and backups, stop jobs and
unregister the runner with its removal token. Removing identity files does not
unregister it. Removing `/srv/terraform/garage` deletes local objects, metadata
and the RPC secret.
