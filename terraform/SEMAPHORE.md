# Read-only plans in Semaphore

[Semaphore](https://semaphoreui.com) community edition at
`https://semaphore.thecavespace.net` runs Terraform plans for `cloudflare` and
`unifi` from the UI or on a schedule. It cannot change infrastructure: apply
stays in the [Actions approval workflow](README.md#plan-and-apply). `crafty` has
no template, because its provider needs a full-access administrator key.

| Part | Where | Holds |
| --- | --- | --- |
| Server and UI | `apps/semaphore`, Admin gateway, Admin/VPN only | Users, templates, schedules, task logs; no credentials |
| Runner | `semaphore-runner.service` on Houston ([role](../infra/ansible/README.md#semaphore-plan-runner)) | Read-only Garage profile and plan inputs |

The server sends every task to a remote runner
(`SEMAPHORE_DEFAULT_GLOBAL_RUNNERS_MODE=require`). With the runner offline, a
task waits in the queue; the pod has no credentials and no egress beyond DNS.
The runner polls `https://semaphore.thecavespace.net/api/internal/runners`,
the only Semaphore path the Admin gateway allows from Houston. It clones the
public repository, runs one task at a time through `/usr/local/bin/terraform`
and so holds Houston's [shared lock](../infra/ansible/README.md#terraform-and-locking)
for each Terraform command.

## Read-only credentials

Apply is not disabled in Semaphore; it fails because every credential the
runner holds is read-only.

| Target | Credential | Created by |
| --- | --- | --- |
| Garage state | Key `semaphore-plan`: read on `terraform-state`; no write, owner or bucket creation | The `semaphore_runner` role, which refuses to save a key that can write |
| Cloudflare | API token with **Workers R2 Storage Read** and **Cloudflare Tunnel Read** for the account, and **Zone Read**, **DNS Read**, **Zone WAF Read**, **Cache Rules Read** and **SSL and Certificates Read** for `thecavespace.net` | Cloudflare dashboard |
| UniFi | Local **View Only** administrator, separate from the Actions account | UniFi Network → Admins & Users |

Each root's inputs are an ignored, mode-600 `.tfvars` file on the controller,
copied to `/srv/terraform/semaphore-runner/inputs/<root>.tfvars` by the role:

- `cloudflare.tfvars`: `cloudflare_account_id` and the read-only
  `cloudflare_api_token`.
- `unifi.tfvars`: the variables from `unifi/terraform.tfvars.example`, with
  the View Only account in `unifi_auth`.

Update an input by editing the controller file and applying the
`semaphore_runner` role. Revoke a credential in its console to cut the
runner off immediately.

## Configure the project

Sign in as `admin` with the password from the `semaphore-secret`
SealedSecret. In Admin → Runners, the Houston runner must be **Active** and
**Default**; tasks without a runner tag go only to default runners.

Create one project, `homelab`, with:

| Object | Setting |
| --- | --- |
| Key store | The built-in `None` key; no other keys |
| Repository | `https://github.com/bart-kochanowicz/homelab.git`, branch `main`, key `None` |
| Inventory | `default`, type Terraform workspace, workspace `default` |
| Environment `cloudflare` | Environment variables `TF_CLI_ARGS_plan` and `TF_CLI_ARGS_apply`, both `-var-file=/srv/terraform/semaphore-runner/inputs/cloudflare.tfvars`; no secrets |
| Environment `unifi` | The same with `unifi.tfvars` |
| Template `plan-cloudflare` | App Terraform, path `terraform/cloudflare`, environment `cloudflare`, auto approve off |
| Template `plan-unifi` | App Terraform, path `terraform/unifi`, environment `unifi`, auto approve off |

Keep provider credentials, `TF_VAR_*` values and AWS variables out of
environments and the key store; they would be stored in the database and its
backups. The runner's configuration already sets the Terraform binary, the
Garage backend settings, `-lockfile=readonly` and the Garage profile.

Run a template with **Plan** checked: the task stops after `plan` and frees the
runner. A task without it waits for confirmation after the plan and holds the
only runner slot until it is confirmed, rejected or stopped. A nightly drift
check is a schedule on each template with **Plan** checked.

## Check that apply fails

Repeat this after creating or changing any credential. With a plan that shows
changes (for example, from a branch that is not merged), run the template
without **Plan** and confirm Apply. The task must fail at the first provider
call with an authorization error. Then check that state is unchanged:

```bash
terraform -chdir=terraform/unifi state pull | jq .serial
```

Run it in a [local plan session](LOCAL_PLAN.md) before and after; the serial
must be the same. If a change was applied, revoke that credential, run an
Actions plan and approve the repair.

## Operations

```bash
kubectl -n semaphore rollout status deployment/semaphore
kubectl -n semaphore logs deployment/semaphore --tail=50
ssh houston-01 'systemctl status semaphore-runner.service'
ssh houston-01 'journalctl -u semaphore-runner.service -n 100'
```

- **Runner offline**: check the service and its journal on Houston, then the
  UniFi DNS record and the gateway rule. Tasks stay queued meanwhile.
- **Re-register**: delete the runner in Admin → Runners, stop the service,
  remove `/srv/terraform/semaphore-runner/home/runner-token` and register again
  as in the [role guide](../infra/ansible/README.md#semaphore-plan-runner).
- **Rotate the registration token**: reseal `runner-registration-token`, sync
  the `semaphore` Application and run
  `kubectl -n semaphore rollout restart deployment/semaphore`; the server reads
  the token only at start. The registered runner keeps its own token.
- **Admin password**: the init container sets it only when `admin` does not
  exist. Change it later in the UI.
- **Lost database**: restore it from K8up ([backups](../docs/backups.md)) or
  recreate the project from the table above; the runner then needs
  re-registration.
- **Upgrade**: change the image in `apps/semaphore/deployment.yaml` and the
  runner pins in `infra/ansible/inventory/host_vars/houston-01.yml` together,
  then apply the role while no task runs.
