# Dependency updates

The hosted [Renovate app](https://github.com/apps/renovate) reads
[`renovate.json`](../renovate.json) and opens update pull requests on Saturdays, three
days after a release where the registry publishes dates. It is configured never to merge.
The **Dependency Dashboard** issue lists the pending updates; tick an entry there to get its
pull request at once, for example for a security fix.

Some updates wait on the dashboard until someone approves them:

| Update | What to do |
| --- | --- |
| Any major version | Read the release notes |
| n8n minor and major versions | Check that it is the stable release; n8n tags betas as normal versions |
| Cilium | Plan the `make -C system bootstrap-cilium` rollout |
| Terraform, Garage, GitHub runner | Before merging, set the new `*_sha256` values in `infra/ansible/inventory/host_vars/houston-01.yml` by hand and follow the [Houston guide](../infra/ansible/README.md) |
| Talos client on Houston | Update it before the nodes: [Talos upgrades](talos-upgrade.md) |
| Envoy minor versions | Check which versions Envoy Gateway supports |

Kubernetes tools stay below the version limit in `renovate.json`; raise it as part of a
[Kubernetes upgrade](kubernetes-upgrade.md). ArgoCD's Redis stays on the minor version of
its chart; raise that limit together with the chart. Renovate does not track the Talos and
Kubernetes versions on the nodes or the UniFi Network application.

Before merging, follow the image update rules in [Application backups](backups.md) for
applications that migrate data. A chart and its images arrive in one pull request; check
that it holds all of them, because an image without a release date does not wait the three
days. After merging, applications with automated sync deploy at once. They include
`apps/`, monitoring, logging, cert-manager and SealedSecrets. The others need a manual
step, listed in the
[`platform-sync` skill](../.agents/skills/platform-sync/SKILL.md).

## Adding a pin

Renovate finds images in manifests, charts, Terraform, Python and `aqua.yaml` by itself.
A version it cannot recognize, such as an image tag without its repository, needs a
comment on the line above:

```yaml
# renovate: datasource=docker depName=quay.io/metallb/controller
tag: v0.16.2@sha256:...
```

Check the file after an edit:

```bash
docker run --rm -v "$PWD:/repo:ro" -w /repo renovate/renovate:45 \
  renovate-config-validator --strict renovate.json
```
