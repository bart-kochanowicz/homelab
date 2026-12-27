# Kubernetes upgrades

Talos upgrades Kubernetes with `talosctl upgrade-k8s`: the control plane first, then
the kubelets, then CoreDNS. Go through every minor version, each time to its latest
patch. Nodes do not reboot.

Each step takes about four minutes. The API disappears for short periods, so
controllers that hold a lease (cert-manager, K8up, Envoy Gateway, the Cilium operator)
restart once or more. Application pods normally keep running, but a kubelet upgrade
may restart them, which would seal Vault.

## Before the first version

1. Check that the target is supported by the
   [running Talos](https://docs.siderolabs.com/talos/v1.14/getting-started/support-matrix),
   and tested with the
   [running Cilium](https://docs.cilium.io/en/v1.20/network/kubernetes/compatibility/).
   Cilium 1.20 is tested up to Kubernetes 1.36.
2. Read "Urgent Upgrade Notes" in the changelog of every minor version on the way.
3. [Update the validation schemas](../tests/README.md#downloaded-crds-and-schemas)
   and run `make validate`.
4. Have two Vault unseal shares ready, and stop running Minecraft servers in Crafty.
5. Stop `talos-etcd-backup.timer` on Houston, so that no scheduled backup meets a
   missing API. The backups below start the service directly.

## Each version

Use the `talosctl` version that matches the nodes. Take a new etcd backup before each
version. Continue only when the command prints `Result=success` and a start time from
this moment; without a new start time the result belongs to an older run:

```bash
ssh -t houston-01 'sudo systemctl start talos-etcd-backup.service &&
  systemctl show talos-etcd-backup.service -p Result -p ExecMainStartTimestamp'
```

Then preview the upgrade and run it. Continue only when the preview reports no removed
flags or API versions. It also shows every change to the CoreDNS manifests; the upgrade
overwrites manual edits there.

```bash
version=1.36.8
talosctl --context admin@homelab-prod -e 10.0.70.11 -n 10.0.70.11 upgrade-k8s --to "$version" --dry-run
talosctl --context admin@homelab-prod -e 10.0.70.11 -n 10.0.70.11 upgrade-k8s --to "$version" \
  --with-docs=false --with-examples=false
```

If the command fails, fix the cause and run it again; it continues where it stopped.

Afterwards both nodes must report the new version. Repeat the
[Talos checks](talos-upgrade.md#checks-after-each-node), and check that Vault is
unsealed and that nothing except `Watchdog` is firing.

## After the last version

Start `talos-etcd-backup.timer` again and set the new version in:

- `kubectl` in `aqua.yaml` and `--kube-version` in `tests/test_vault.py`;
- the `pod-security.kubernetes.io/*-version` labels in the namespace manifests under
  `system/`. Preview them first; a warning names existing pods the new rules would
  reject. Pods that are not there at that moment, such as K8up and CronJob pods, are
  not checked, so also read the policy changes in the Kubernetes changelog:

  ```bash
  kubectl --context homelab-prod label namespace --dry-run=server --overwrite \
    -l pod-security.kubernetes.io/enforce pod-security.kubernetes.io/enforce-version=v1.36
  ```

- the versions in [Talos and etcd recovery](talos-etcd-recovery.md).

## Going back

Kubernetes does not support downgrading the control plane to an earlier minor version.
Fix forward when possible. The alternative is recovery from the backup taken before the
step. It wipes the control plane's EPHEMERAL partition, needs explicit approval and is
**untested on this cluster**.

The upgrade writes the new versions into both machine configurations, and the wipe
keeps them. Follow [Talos and etcd recovery](talos-etcd-recovery.md#recover-the-single-control-plane)
with the backup from before the step, and return both nodes to its configurations just
before the `reset` command. The worker goes first, because a kubelet must not be newer
than the API server:

```bash
talosctl --talosconfig "$verified_restore/talosconfig" -e 10.0.70.11 -n 10.0.70.12 \
  apply-config --mode=no-reboot --file "$verified_restore/worker.yaml"
talosctl --talosconfig "$verified_restore/talosconfig" -e 10.0.70.11 -n 10.0.70.11 \
  apply-config --mode=staged --file "$verified_restore/controlplane.yaml"
```

The staged configuration takes effect with the reboot that `reset` performs. Before
`bootstrap`, check that the control plane's configuration names the old version.
