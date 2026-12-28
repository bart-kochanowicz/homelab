# Application backups

All schedules use **Europe/Warsaw**. Sources below are PVCs, with subdirectories
shown where only part of a claim is copied.

| Data | Source | Destination | Schedule | Retention |
| --- | --- | --- | --- | --- |
| Home Assistant | `home-assistant-data-nvme` | Houston / K8up | Daily 03:00 | 7 daily, 4 weekly, 3 monthly |
| n8n | `n8n-data-nvme` | Houston / K8up | Daily 03:00 | 7 daily, 4 weekly, 3 monthly |
| Grafana | `grafana-data-nvme` | Houston / K8up | Daily 03:00 | 7 daily, 4 weekly, 3 monthly |
| Vault | Raft snapshot API | Houston / K8up | Daily 03:00 | 7 daily, 4 weekly, 3 monthly |
| Crafty panel | `crafty-data-nvme`, `app-config/` | Houston / K8up | Monday 03:00 | 1 daily, 4 weekly |
| Minecraft ATM10 8.3 | `crafty-data-nvme`, `servers/<server-id>/` | Worker SATA / ZIP | Monday 03:00 | 4 latest archives |

`system/backups/values.yaml` selects the K8up sources. Each application uses its
namespace as the repository name under Houston's `/srv/terraform/backups/restic/`.
Restic retention buckets can overlap; Crafty's daily and weekly settings do not
necessarily retain five snapshots. K8up requires a positive daily retention value;
zero defaults to 14 days. Sunday checks at 04:00 verify every stored data block;
pruning runs at 05:00.

Each K8up application backup mounts the application's PVC read-only, uses SQLite's online backup
command and prepares a tar archive containing the database and a `files.tar`
archive of the remaining files before streaming it to restic. Applications
keep running. Database copies are transactional; other files are copied during
normal operation and do not form an atomic application-wide snapshot. Preparation
has a 4 GiB staging limit for both intermediate and final archives and does not
change PVC ownership.

Each K8up backup, including Vault's, waits 60 seconds after it has sent its archive.
Kubernetes closes an `exec` stream as soon as the command ends and
[drops output that was not read yet](https://github.com/kubernetes/kubernetes/issues/142376).
Without the wait, a slow backup can log `streaming data failed` and start again. Keep
it until the running Kubernetes and containerd versions both contain the fix.

Vault's backup runs in its own `vault-backup` namespace, because K8up may execute
commands in every pod of a namespace it backs up. It never touches Vault's volumes.
The preparation pod signs in with a short-lived service account token, asks Vault
for a Raft snapshot and checks that the file is complete. A sealed Vault fails the
backup and raises the backup alert; unseal it and start a new backup. The Vault role is set up with
`scripts/vault-backup-access.sh`; see [Vault](../system/vault/README.md#backup-access).
Audit logs are not included. Vault keeps the snapshot encrypted, but a snapshot
together with enough unseal shares opens every secret: never store shares on
Houston, the worker or in the cluster. Old snapshots keep deleted and rotated
secrets until retention removes them, so change a leaked secret at its source.

Home Assistant's `media/front-door` directory, the archive of door camera
snapshots (90 days, 14 for those without a person in `no-person`), is excluded: backups would retain deleted photos for months. Restored
instances start with an empty archive.

Home Assistant also backs up ZHA's `zigbee.db` through SQLite's backup API.
Every database listed in `additionalDatabases` is required. Missing databases and
SQLite backup errors fail preparation. Restore both HA databases alongside `files.tar`.
Keep a protected ZHA network export from **Settings > Zigbee > Download Backup**
and the SONOFF console configuration export; network exports contain secret keys.
Never connect a restored ZHA instance to the production coordinator while the
running instance owns it.

Crafty's preparation mounts only the `app-config` subdirectory of `crafty-data-nvme`.
It copies `db/crafty.sqlite` through SQLite's backup API. Runtime `session.lock` and
recreated `db/servers` statistics/cache data are excluded; game files use Crafty's
separate SATA backups. Restore the panel configuration and game directories together.

Minecraft's native policy stops the game for the ZIP copy and restarts it only
if it was running. The panel stays up. Terraform manages this policy and its
schedule in [terraform/crafty](../terraform/crafty/README.md).

Prometheus, Alertmanager, Loki and Alloy positions have no scheduled backup.
The repository configures no offsite replication of application backups or copy
of Minecraft ZIPs off the worker. [R2 backups](../terraform/R2_BACKUP.md) cover
Terraform state only. A lost worker also makes its SATA backups unavailable.

The control plane has a separate [Talos/etcd recovery procedure](talos-etcd-recovery.md).
Its encrypted repository on Houston is independent of the application repositories.

## Storage and credentials

The [Houston REST-server](../infra/ansible/README.md#application-backup-storage)
uses TLS and separate bcrypt credentials for each repository. Restic encrypts
contents with separate repository passwords. Its 90 GiB storage limit covers all
repositories together; it is an application limit, not a filesystem quota.
Houston accepts connections only from the cluster nodes and Houston itself. Backup jobs reach only
the Kubernetes API and this storage endpoint; preparation pods have no network access,
except Vault's, which reaches only cluster DNS and Vault.

Strict SealedSecrets contain each namespace's `k8up-repo` credentials. Private
source files are under `.secrets/houston-restic/`; keep an independent protected
copy of repository passwords, TLS keys and the offline CA key. Losing a repository
password prevents recovery. `system/backups/ca.crt` is public trust material.
Keep a separate [SealedSecrets key recovery copy](sealed-secrets-recovery.md);
application PVC backups do not contain the controller's keys.
Renew the server certificate before expiry, preserving its IP SAN and distributing
new CA trust before a CA change.

For an HTTP-password rotation, prepare the bcrypt file and matching SealedSecret.
Apply Houston's credentials while backup jobs are idle, then sync `backups` and
verify access and an existing snapshot restore. Keep repository encryption passwords
unchanged so existing snapshots remain readable.

Install CRDs before the operator. The operator chart skips Helm hooks because
its legacy cleanup hook removes old executor RBAC across namespaces. Sync backup
definitions only after storage and credentials are ready. All three ArgoCD backup
Applications (`backup-crds`, `backup-operator`, `backups`) require manual
synchronization. Before enabling schedules, run one backup and an isolated
restore per application; review retention with restic's
`forget --dry-run` before allowing pruning.

## Inspect and restore

```bash
kubectl --context homelab-prod get schedules,backups,checks,prunes -A
kubectl --context homelab-prod -n n8n logs job/JOB_NAME
ssh houston-01 'journalctl -u restic-server.service --since today'
```

For an isolated restore on the MacBook, select a snapshot belonging to a
**completed successful Backup**, not an unchecked `latest` snapshot.
Set `backup_namespace` and `database` from this table; the example uses n8n:

| Application | Namespace | Database |
| --- | --- | --- |
| Home Assistant | `home-assistant` | `home-assistant_v2.db`, `zigbee.db` |
| n8n | `n8n` | `database.sqlite` |
| Grafana | `monitoring` | `grafana.db` |
| Crafty panel | `crafty-controller` | `db/crafty.sqlite` |

Run from the repository root. Open an SSH tunnel in another terminal:
`ssh -N -L 127.0.0.1:48444:10.0.70.10:8444 houston-01`.

```bash
backup_namespace=n8n
database=database.sqlite
export RESTIC_REPOSITORY="rest:https://127.0.0.1:48444/$backup_namespace/"
export RESTIC_REST_USERNAME="$backup_namespace"
export RESTIC_REST_PASSWORD="$(cat ".secrets/houston-restic/$backup_namespace.http-password")"
export RESTIC_PASSWORD_FILE="$PWD/.secrets/houston-restic/$backup_namespace.repo-password"
umask 077
restore_dir=$(mktemp -d "${TMPDIR:-/tmp}/application-restore.XXXXXX")
restic --cacert system/backups/ca.crt snapshots
restic --cacert system/backups/ca.crt ls SNAPSHOT_ID
restic --cacert system/backups/ca.crt dump SNAPSHOT_ID ARCHIVE_PATH > "$restore_dir/archive.tar"
mkdir -p "$restore_dir/data/$(dirname "$database")"
tar -xf "$restore_dir/archive.tar" -C "$restore_dir"
cp "$restore_dir/$database" "$restore_dir/data/$database"
tar -xf "$restore_dir/files.tar" -C "$restore_dir/data"
sqlite3 -readonly -bail "$restore_dir/data/$database" 'PRAGMA integrity_check;'
unset RESTIC_REST_PASSWORD
```

Replace `SNAPSHOT_ID` and `ARCHIVE_PATH` using `snapshots` and `ls` output.
For Crafty, `data/` contains `app-config/` contents, not the whole PVC.
For Home Assistant, copy both database files into `data/` and run the integrity
check for each; the command above copies only the selected database.
Download the matching Minecraft ZIP from Crafty, check it with `unzip -t` and
extract it into a separate test directory. Inspect configuration and test each
application separately.

### Vault

Test a Vault snapshot in a container without network access. Set
`backup_namespace=vault-backup`, run the commands above through `restic ls`, then save
the `.snap` file and restore it. The temporary configuration allows creating a
root token from unseal shares; do not set that option on the running server.

```bash
restic --cacert system/backups/ca.crt dump SNAPSHOT_ID ARCHIVE_PATH > "$restore_dir/vault.snap"
unset RESTIC_REST_PASSWORD
cat > "$restore_dir/vault.hcl" <<'HCL'
storage "raft" {
  path    = "/vault/file"
  node_id = "restore"
}
listener "tcp" {
  address     = "127.0.0.1:8200"
  tls_disable = true
}
api_addr                      = "http://127.0.0.1:8200"
cluster_addr                  = "http://127.0.0.1:8201"
disable_mlock                 = true
enable_unauthenticated_access = ["generate-root"]
HCL
docker run -d --name vault-restore --network none --user 100:1000 \
  --tmpfs /vault/file:uid=100,gid=1000,mode=0700 \
  --tmpfs /vault/audit:uid=100,gid=1000,mode=0700 \
  -v "$restore_dir:/restore:ro" -e VAULT_ADDR=http://127.0.0.1:8200 \
  --entrypoint vault "$(yq -r .images.vault system/backups/values.yaml)" \
  server -config=/restore/vault.hcl
sleep 5
docker exec vault-restore vault operator init -key-shares=1 -key-threshold=1 \
  -format=json > "$restore_dir/temporary.json"
docker exec vault-restore vault operator unseal \
  "$(jq -r '.unseal_keys_b64[0]' "$restore_dir/temporary.json")"
sleep 5
docker exec -e VAULT_TOKEN="$(jq -r .root_token "$restore_dir/temporary.json")" \
  vault-restore vault operator raft snapshot restore -force /restore/vault.snap
```

The copy now has the original data and is sealed with the original shares. Enter
them only at the prompts. Repeat each command marked *per share* with a different
share until Vault reports that the threshold is reached:

```bash
docker exec -it vault-restore vault operator unseal          # per share
docker exec vault-restore vault operator generate-root -init # prints an OTP
docker exec -it vault-restore vault operator generate-root   # per share
docker exec vault-restore vault operator generate-root \
  -decode=ENCODED_TOKEN -otp=OTP
docker exec -it vault-restore sh -c 'read -rs VAULT_TOKEN; export VAULT_TOKEN
  vault secrets list; vault auth list; vault policy list'    # paste the root token
```

Compare the lists with the running Vault, then remove the copy and its files:

```bash
docker rm -f vault-restore
rm -rf "$restore_dir"
```

Restoring over the running Vault replaces its whole contents, loses every change
made after the snapshot and needs the original unseal shares.

Restic integrity checks and successful job status do not replace restore tests.
An in-place restore requires explicit approval, an application stop and protection
from ArgoCD self-heal.

n8n, Home Assistant and Grafana may migrate persisted data on startup. Before an
image update, verify a completed backup and test the target version against an
isolated restored copy with external network access disabled.
An image rollback does not revert schema migrations; recovery may require the
matching pre-update backup and image.
