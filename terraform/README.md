# Terraform

| Root | Resources | Garage state key |
| --- | --- | --- |
| [cloudflare](cloudflare/) | Private R2 state backups, email DNS, Home Assistant's remote access and the outage alarm | `prod/homelab/terraform.tfstate` |
| [unifi](unifi/) | LANs, Wi-Fi, ports, DNS, firewall, VPN and site settings | `prod/unifi/terraform.tfstate` |
| [crafty](crafty/) | Minecraft server API configuration | `prod/crafty/terraform.tfstate` |

Deployable roots live in `terraform/<name>/`; shared modules live in `modules/`.
Each root has its own state. Tool versions come from `aqua.yaml` and committed
provider lock files.

## Plan and apply

Successful `main` validation starts the
[Terraform workflow](https://github.com/bart-kochanowicz/homelab/actions/workflows/terraform-dispatch.yaml).
Houston creates plans in the private automation repository. Only plans with
changes, or whose result cannot be read, ask for approval. Review the linked
plan logs, then use **Review deployments → Approve and deploy** to apply those
saved plans. Changed source, changed state or an expired plan requires a new
plan and approval.

Manual runs select `all`, `cloudflare`, `unifi` or `crafty` and plan the current
`main` only after its latest Validate run passed. Set `approve_unchanged` to
apply a plan without changes: it initializes a new root's empty state, or
repeats a [state backup](R2_BACKUP.md) that failed after an apply.

New plans cancel older runs that still wait for approval. A single-root run
keeps those of the same commit, because they may cover other roots.

`AUTOMATION_DISPATCH_TOKEN` starts the private runs. Store it only in the
`terraform-plan` and `terraform-production` environments, both limited to
`main`; only `terraform-production` has a required reviewer. A workflow on any
branch could read a repository secret, and GitHub falls back to one without a
warning when an environment lacks the token. To replace the token, paste the new
value into both:

```bash
gh secret set AUTOMATION_DISPATCH_TOKEN --repo bart-kochanowicz/homelab --env terraform-plan
gh secret set AUTOMATION_DISPATCH_TOKEN --repo bart-kochanowicz/homelab --env terraform-production
```

The runner reads [private Actions credentials](https://github.com/bart-kochanowicz/homelab-automation#github-configuration).
Local plans use read-only Garage access;
deployment runs through Actions.

- [Local plans on macOS](LOCAL_PLAN.md)
- [State backups and recovery](R2_BACKUP.md)
- `make validate` checks configuration without infrastructure access.

## Storage and DNS

Garage stores state in `terraform-state` on Houston at `http://127.0.0.1:3900`.
Initialization reads [garage.s3.tfbackend](garage.s3.tfbackend) through
`-backend-config`. Root `.tfvars` files supply provider inputs, not backend settings.
State and saved plans contain credentials and belong outside Git.

Garage has no native S3 locking. Houston's Terraform wrapper and local SSH
sessions hold the [shared host lock](../infra/ansible/README.md#terraform-and-locking).
Do not delete its lock file.

Cloudflare DNS contains a DMARC record for email. Its policy `p=none` does not ask
receivers to reject unauthenticated messages, and it requests no reports. Private
service names are managed in UniFi.

[The outage alarm](modules/cloudflare/heartbeat/) is a Worker with a D1 database and
a cron trigger. Alertmanager reaches it at `workers.dev`, so it has no route in the
zone. It sends from `alarm@thecavespace.net`: Cloudflare creates and locks the MX,
SPF and DKIM records under `cf-bounce` itself, so they are not in `dns.tf`. The
recipient must open Cloudflare's confirmation link once after the first apply,
unless it is the account's own address, which Cloudflare verifies itself.
Operation is described in the
[monitoring guide](../system/monitoring/README.md#outage-alarm).

`ha-remote.thecavespace.net` is the only proxied record: it leads through a
Cloudflare Tunnel to Home Assistant, for devices with an enrolled client
certificate. [The module](modules/cloudflare/remote-access/) manages the tunnel,
the certificates, the hostname's mTLS setting, the zone's custom rule and cache rule,
the tunnel's routes and the record, which depends on the rules. Custom rules and
cache rules each have one ruleset per zone, so Terraform owns every rule of those two
kinds; a rule added in the dashboard shows up as drift. The module also replaces the
zone's list of mTLS hosts; destroying it leaves the host there, to be removed in the
dashboard. Enrolment and the emergency stop are in
[Home Assistant remote access](../docs/security-runbook.md#home-assistant-remote-access).
