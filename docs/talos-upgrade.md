# Talos upgrades

Upgrade one minor version at a time, always to its latest patch: Sidero tests
migrations only between adjacent minors. Read the release notes of every version on
the way, and check that Talos supports the running Kubernetes and that Cilium
supports the new kernel. [Kubernetes](kubernetes-upgrade.md) is upgraded separately.

Each node reboots once and takes about two minutes. While the control plane restarts, the API
is down for about a minute and the private gateways may refuse connections for two or three.
The worker runs nearly every application, so its reboot stops Home Assistant for
one to three minutes and **leaves Vault sealed**.

## Before the first node

1. Have someone near the worker with a monitor and keyboard. It cannot be power-cycled
   remotely, and Home Assistant and the tunnel stay down if it does not boot.
2. Keep USB storage unplugged from the worker. Its Minecraft disk is configured as
   `/dev/sda`, a name that a USB drive can take.
3. Have two Vault unseal shares ready, and stop running Minecraft servers in Crafty.
4. Raise `talos_backup_release` first if it is older than the target, then
   [apply the role](talos-etcd-recovery.md#enable-scheduled-backups).
5. Run `talos-etcd-backup.service` on Houston and require `Result=success`. Then stop
   `talos-etcd-backup.timer`, so that no backup meets a rebooting API.
6. Download `talosctl` in the target version, check it against the release's
   `sha256sum.txt`, and run `talosctl validate --mode metal` on both saved
   machine configurations.

## Each version

Use the client of the target version. Always pass `-n`: the context's default
node is the worker. Never use `--force`. The image ID is the Image Factory schematic
without extensions; Talos 1.14 no longer publishes its installer on `ghcr.io`.

```bash
version=v1.14.9
image=factory.talos.dev/metal-installer/376567988ad370138ad8b2698212367b8edcb69b5fd68c80be1f2ec7d603b4ba:$version
talosctl --context admin@homelab-prod -e 10.0.70.11 -n 10.0.70.11 upgrade --image "$image" --wait
# Run the checks below. Continue only when all of them pass.
talosctl --context admin@homelab-prod -e 10.0.70.11 -n 10.0.70.12 upgrade --image "$image" --wait
# Unseal Vault, then repeat the checks.
```

## Checks after each node

```bash
talosctl --context admin@homelab-prod -e 10.0.70.11 -n 10.0.70.11,10.0.70.12 version
talosctl --context admin@homelab-prod -e 10.0.70.11 -n 10.0.70.11 etcd status
talosctl --context admin@homelab-prod -e 10.0.70.11 -n 10.0.70.11 etcd alarm list
talosctl --context admin@homelab-prod -e 10.0.70.11 -n 10.0.70.11 get addresses | grep wg0
talosctl --context admin@homelab-prod -e 10.0.70.11 -n 10.0.70.12 get mountstatus | grep -E 'EPHEMERAL|minecraft'
kubectl --context homelab-prod get nodes -o wide
kubectl --context homelab-prod get pods -A |
  awk '{split($3, r, "/")} $4 != "Completed" && ($4 != "Running" || r[1] != r[2])'
kubectl --context homelab-prod get applications -n argocd
cilium status --context homelab-prod --wait
```

`talosctl health` always ends with `etcd member ips ["10.0.0.1"] are not subset`,
because etcd deliberately advertises its `wg0` address. The etcd checks before that line
still count. Cilium measures node connectivity every 1.5 minutes, so wait until both agents
report a fresh `2/2 reachable`:

```bash
for pod in $(kubectl --context homelab-prod -n kube-system get pods -l k8s-app=cilium -o name); do
  kubectl --context homelab-prod -n kube-system exec "$pod" -c cilium-agent -- \
    cilium-dbg status | grep 'Cluster health'
done
```

After the worker, also check that Vault is unsealed, Home Assistant opens and its Zigbee devices
are available, and Loki receives logs from both nodes. Stop when a node does not return, a volume is
missing, or etcd or Cilium is unhealthy.

## After the last node

1. Set `machine.install.image` to the new image on both nodes. An upgrade leaves the
   old value there, and a rebuilt node would install it. Preview with
   `--dry-run`; the diff can contain secrets, so keep it in a private file:

   ```bash
   umask 077
   for node in 10.0.70.11 10.0.70.12; do
     talosctl --context admin@homelab-prod -e 10.0.70.11 -n "$node" patch machineconfig --mode=no-reboot \
       --patch "{\"machine\":{\"install\":{\"image\":\"$image\"}}}" \
       > ".secrets/talos-image-$node.log" 2>&1 || echo "FAILED $node"
     talosctl --context admin@homelab-prod -e 10.0.70.11 -n "$node" \
       get mc v1alpha1 -o yaml | yq '.spec' | yq 'select(.machine) | .machine.install.image'
   done
   ```

   Both nodes must print the new image.

2. Run the Houston backup again and start `talos-etcd-backup.timer`. When etcd changed
   its minor version, rehearse the
   [offline restore](talos-etcd-recovery.md#verify-and-prepare-recovery-offline) with the
   new etcd image. Update the versions in that guide.

## Going back

Talos boots the previous version by itself when the new one fails to start; the boot
menu offers it too. `rollback` returns to the previous version, one step only. For the
worker, any version:

```bash
talosctl --context admin@homelab-prod -e 10.0.70.11 -n 10.0.70.12 rollback
```

**A rollback of the control plane is not enough across an etcd minor version.** Talos 1.14
runs etcd 3.7, and etcd 3.6 cannot open its data. To return to Talos 1.13:

```bash
umask 077
talosctl --context admin@homelab-prod -e 10.0.70.11 -n 10.0.70.11 etcd snapshot .secrets/etcd-before-downgrade.snapshot
talosctl --context admin@homelab-prod -e 10.0.70.11 -n 10.0.70.11 etcd downgrade validate 3.6
talosctl --context admin@homelab-prod -e 10.0.70.11 -n 10.0.70.11 etcd downgrade enable 3.6
# Repeat until STORAGE shows 3.6. Rolling back earlier leaves data etcd 3.6 cannot open.
talosctl --context admin@homelab-prod -e 10.0.70.11 -n 10.0.70.11 etcd status
talosctl --context admin@homelab-prod -e 10.0.70.11 -n 10.0.70.11 rollback
```

This path is untested on this cluster. If it fails, use the
[recovery procedure](talos-etcd-recovery.md#recover-the-single-control-plane) on Talos 1.13
with the backup taken before the upgrade and `etcd_image` set to v3.6.14. It wipes the
control plane's EPHEMERAL partition and needs explicit approval.

References: [upgrading Talos](https://docs.siderolabs.com/talos/v1.14/configure-your-talos-cluster/lifecycle-management/upgrading-talos),
[etcd 3.7 downgrade](https://etcd.io/docs/v3.7/downgrades/downgrade_3_7/).
