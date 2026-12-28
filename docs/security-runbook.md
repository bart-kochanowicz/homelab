# Platform operations

## Inventory

The cluster has one control plane and one worker on Servers VLAN 70. Houston
runs Terraform, Garage state storage and encrypted backup repositories.

| Host | Kubernetes name | Address |
| --- | --- | --- |
| `control-plane-01` | `talos-p5e-e9e` | `10.0.70.11` |
| `worker-01` | `talos-2jn-7he` | `10.0.70.12` |
| `houston-01` | — | `10.0.70.10` |

Cluster hardware: ThinkCentre m720q (i3-8100T, 8 GB RAM, 256 GB SSD) and m920q
(i5-8500T, 32 GB RAM, 512 GB SSD). Houston is a Dell Wyse 3040.
The Kubernetes API is `https://10.0.70.11:6443`; the kubeconfig context is `homelab-prod`.

## Network and access

Cilium handles Kubernetes Services, pod policies and the Talos host firewall.
Envoy Gateway terminates HTTPS on two private gateways. MetalLB allocates and
announces their virtual IPs on the Servers VLAN:

| Gateway | VIP | Access |
| --- | --- | --- |
| Home | `10.0.70.200` | Home Assistant from Home, Admin and WireGuard |
| Admin | `10.0.70.201` | Administrative panels and webhooks from Admin and WireGuard |

Houston (`10.0.70.10`) may reach only Crafty's `/api/v2/servers` API and its
subpaths through Admin. Envoy checks source IP, hostname and path together;
API authentication remains required. Verify authorization before widening
Service or Cilium source ranges. SecurityPolicy resources belong to the platform.
Both gateways use the TCP peer address for client IP detection; forwarded
headers from clients are not trusted for access decisions.

UniFi provides private DNS and routes traffic between VLANs. Talos uses
`10.0.70.1` as upstream DNS so CoreDNS can resolve these records too.
`talos/patches/dns.yaml` is a JSON Patch: strategic merge appends resolvers
instead of replacing the list.

| Service | Address |
| --- | --- |
| Home Assistant | `https://ha.thecavespace.net` |
| Home Assistant, enrolled devices on the internet | `https://ha-remote.thecavespace.net` |
| Crafty | `https://crafty-controller.thecavespace.net` |
| ArgoCD | `https://argocd.thecavespace.net` |
| n8n editor | `https://n8n.thecavespace.net` |
| n8n webhooks | `https://n8n-webhook.thecavespace.net/` |
| Grafana | `https://grafana.thecavespace.net` |
| Vault | `https://vault.thecavespace.net` |
| Minecraft Java | `atm.mc.thecavespace.net` |

Minecraft uses private A/SRV records pointing to the worker on TCP `30000`.
Home, Admin and WireGuard clients can connect. There is no public DNS record or
WAN port forwarding. The NodePort uses `externalTrafficPolicy: Local`; only the
node running Crafty accepts game connections.

Crafty's HTTPS readiness probe checks `/api/v2/crafty/check` on the panel port.
It controls panel routing only: the Minecraft Service publishes not-ready endpoints
so a panel failure does not remove the game's backend. No startup or liveness probe
restarts the shared container. Minecraft startup remains manual. Deployment changes
still restart the shared pod; apply them while the game is stopped.

HTTPS listeners live in [system/gateways](../system/gateways/); routes live with
their applications. Houston (`10.0.70.10`) may use the Admin gateway only for the
Crafty server API; the `private-admin-access` SecurityPolicy denies it every other
path and hostname. Envoy proxy egress and backend ingress must both allow the
backend port. Prometheus can scrape ArgoCD on `8083` and Grafana on `3000`.

Home Assistant uses host networking. Namespace policies do not isolate it;
Cilium host rules allow n8n, the Home proxy and `cloudflared` to reach TCP `8123`. Those rules
apply to every process listening on that node port. Host egress is unrestricted.

```bash
kubectl get gateways -A
kubectl -n private-home get service envoy-private-home
kubectl -n private-admin get service envoy-private-admin
```

For access problems, check UniFi DNS, router rules, Gateway/HTTPRoute conditions
and Cilium verdicts, in that order. Use fresh connections when checking policy
changes. Host `PolicyAuditMode` logs verdicts without enforcing drops and resets
when the Cilium agent restarts. Finish the policy review before restarting agents.

Both nodes get their addresses by DHCP, and `homelab-host-firewall` admits the
router's replies on UDP `68`. Without that rule the host firewall drops the replies,
and a node whose link drops may not get its address back: it stays `NotReady` and
does not answer ping, while its UniFi port still has link. A policy sync cannot
reach a node in that state; reboot it. See the
[2026-12-23 postmortem](postmortems/2026-12-23-worker-lost-dhcp-address.md) for a
remote repair.

Cilium runs with `allow-localhost: policy`, so traffic from a node's own network
stack reaches a pod only where a policy admits the `host` entity. That covers
Home Assistant on the worker and the kubelet alike. Each pod with an ingress
policy admits `host` on its probe ports only, apart from two node-local clients:
Home Assistant on Mosquitto's MQTT port and the Talos log intake on Alloy's
`1515` and `1516`. On the plain-HTTP APIs of Alertmanager, Prometheus, Loki,
kube-state-metrics, Alloy, sealed-secrets-web and `cloudflared`, it admits only `GET`
on the probe paths. TLS ports of Grafana, Crafty
and the ArgoCD server admit `host` at L4 and rely on their login. n8n's port also
serves its webhooks, which need no login, so Home Assistant can call them. Vault
uses an exec probe and admits no node-local traffic. A new pod with an ingress
policy and an HTTP or TCP probe needs an allowance in the same Application as
that policy: [kubelet-probes.yaml](../system/network-policies/kubelet-probes.yaml),
or the `logging` or `backups` chart.

The `monitoring` and `argocd` namespaces deny ingress by default, so other
namespaces cannot reach Alertmanager, Prometheus or the ArgoCD repo-server,
Redis and Dex. ArgoCD components accept each other; Prometheus scrapes the
application controller on `8082`. If ArgoCD stops reconciling after a policy
change, remove the added policies directly:

```bash
kubectl -n argocd delete networkpolicy default-deny-ingress argocd-components \
  argocd-application-controller-metrics
kubectl -n argocd delete ciliumnetworkpolicy kubelet-probes-argocd-repo-server \
  kubelet-probes-argocd-application-controller
```

Pods left without an ingress policy are not isolated at all, including from the
node. Keep `allow-argocd-server` and `kubelet-probes-argocd-server`: the server
stays isolated and needs its probe allowance.

Roll out a change to probe allowances or to `allow-localhost` in this order:
let `logging` sync, sync `network-policies` and `backups` and wait for the pods to
stay ready, then run `make -C system bootstrap-cilium`. A probe without an
allowance makes its pod unready or restart only after the Cilium change. Check the verdicts on the worker:

```bash
hubble observe --from-identity reserved:host --verdict DROPPED --last 50
```

To roll back, remove `allow-localhost` from `system/cilium/values.yaml` and
rerun `make -C system bootstrap-cilium`.

### Home Assistant remote access

`https://ha-remote.thecavespace.net` leads through a Cloudflare Tunnel to Home Assistant,
so an enrolled phone needs no VPN. It is the only public application route. The way in:

1. Cloudflare refuses every proxied request in the zone with `403`, unless it presents a
   valid, unrevoked client certificate of a device enrolled in
   [remote-access.tf](../terraform/cloudflare/remote-access.tf). An empty list refuses
   everyone. The [module](../terraform/modules/cloudflare/remote-access/) also turns off
   edge caching. Never add an **Allow** entry under the zone's or account's IP Access
   rules, or a **Skip** rule: both bypass the certificate check, and neither Terraform nor
   the scheduled check would notice an Allow entry. Look at that list when you renew a
   certificate.
2. `cloudflared`, in its own namespace, opens connections outwards only. Its
   [policy](../system/network-policies/cloudflared.yaml) allows cluster DNS, Cloudflare's
   tunnel endpoints and Home Assistant's port.
3. Home Assistant still asks for its own login. Keep multi-factor login on for every user.

Cloudflare decrypts this traffic, and its account can remove the certificate check, so keep
two-factor login on there too. The public name is separate from `ha.thecavespace.net`
because UniFi answers only A queries for private names and forwards AAAA and HTTPS queries
to Cloudflare; records for the same name there would lead clients at home to the edge.
Local and WireGuard access use the Home gateway and depend on none of this.

**Enrol a device.** Each device gets its own key, made on the Mac and kept out of the
repository. Run this in a new private directory, with a passphrase for the key and an export
password for the `.p12` file, which the app asks for:

```bash
umask 077
/usr/bin/openssl req -new -newkey rsa:2048 -sha256 -subj "/CN=iphone-bart" \
  -keyout device.key -out device.csr
```

Copy only `device.csr` to `terraform/cloudflare/client-certificates/iphone-bart.csr`; it holds
the public key and the name. Enrol the device in `remote-access.tf`:

```hcl
client_certificates = {
  iphone-bart = {
    csr           = file("${path.module}/client-certificates/iphone-bart.csr")
    validity_days = 1095
  }
}
```

Merge and approve the `cloudflare` plan. Terraform has Cloudflare issue the certificate and
adds it to the rule. Save the certificate from the `remote_access_certificates` output, at
the end of the apply log, as `device.pem`, then bundle it with the key:

```bash
/usr/bin/openssl x509 -in device.pem -noout -subject -enddate
/usr/bin/openssl pkcs12 -export -inkey device.key -in device.pem \
  -name iphone-bart -out device.p12
```

Send `device.p12` to the phone with AirDrop. In the app, open **Settings > Companion App >
Servers**, the server, **Connection > Client Certificate** and import it; a certificate
installed as an iOS profile serves Safari only. Set the external URL to the remote name and the internal URL to
`https://ha.thecavespace.net` for the home Wi-Fi, which needs the location permission.
Run the checks below that need a certificate, then delete the directory and the file on the
phone; a lost key is replaced by a new enrolment.

**Renew.** Enrol the device again under a second name, with a new key, before the old
certificate expires. Import the new one, then remove the old name, which revokes its
certificate. Changing the request of an existing name revokes the old certificate first. An
expired certificate stops remote access only.

**Lost device.** Revoke its certificate in the dashboard, which takes effect without
Terraform. A connection that is already open is not checked again, so also delete the
device's refresh token in the Home Assistant profile of its user, under **Security**. Then
remove the device from `remote-access.tf`.

**Emergency stop.** In the Cloudflare dashboard, open the tunnel `homelab-home-assistant`,
select **Rotate token** on the **Overview** tab, tick **Also disconnect existing replicas**
and confirm. This closes open connections, and the connector cannot return with the old
token. Scaling the Deployment down does not last: ArgoCD restores it. To return, seal the
new token as below.

**Remove it.** Revert the configuration, except the provider version, and wait until ArgoCD
has removed the connector: Cloudflare may refuse to delete a tunnel in use. Then approve
the plan that destroys the record, routes, rules, certificates and tunnel. Remove
`ha-remote` from **Client Certificates > Hosts** in the dashboard and delete the
`cloudflared` namespace; neither goes away by itself.

**Tunnel token.** The dashboard shows it in the tunnel's **Overview**; Terraform does not read
it, which keeps it out of the state. Whoever holds it can run a connector for this tunnel
and receive its traffic. After a leak, use the emergency stop, because a rotation alone
leaves connected replicas running, and delete the refresh tokens in every Home Assistant profile. To rotate,
seal the new token with the `seal-secret` skill as key `token` of Secret
`cloudflared-token` in namespace `cloudflared` (`system/cloudflared/sealed-secret.yaml`),
and after the sync run
`kubectl -n cloudflared rollout restart deployment/cloudflared`.

**Order of deployment.** `cloudflared` syncs by itself; `network-policies` needs a manual
sync, and until then the connector cannot reach Home Assistant. Approve the `cloudflare`
plan last: it publishes the name. A changed `external_url` needs a Home Assistant restart.

**Checks.** The [Remote Access Check](../.github/workflows/remote-access-check.yaml)
workflow requests the public name without a certificate every six hours and fails on
anything but a refusal. If it reports a missing rule, use the emergency stop first.
`CloudflaredDisconnected` fires when no replica has been ready for 10 minutes; a replica is
ready while it has a connection to Cloudflare.

| Guarantee | Check |
| --- | --- |
| Refused without a certificate | From outside: `scripts/check-remote-access.sh ha-remote.thecavespace.net` |
| Refused when not enrolled or revoked | Issue a spare certificate in the dashboard (**SSL/TLS > Client Certificates > Add Certificate**) and expect `403` from `curl --cert device.pem --key device.key https://ha-remote.thecavespace.net/`; revoke it afterwards |
| Tunnel reaches only Home Assistant | `hubble observe --namespace cloudflared --verdict DROPPED` shows no expected traffic; `tests/networking/test_cloudflared.py` pins the allowed peers |
| Remote clients are not local | With an enrolled certificate, send `POST /api/webhook/<id>` and the header `X-Forwarded-For: 10.0.10.5` to a test automation with a local-only webhook trigger; the answer is `200`, but the automation must not run |
| Nothing cached at the edge | With an enrolled certificate, request the same door picture twice; `cf-cache-status` is never `HIT` |
| Local access is independent | `https://ha.thecavespace.net` opens at home while the connector is stopped |

### MQTT broker

Mosquitto ([apps/mosquitto](../apps/mosquitto/)) receives battery, power, button,
uptime, snapshot and live-view messages from the RH-PD10 front-door camera and serves Home
Assistant's MQTT integration. It is the only service in Servers that an IoT
device may reach.

| Item | Value |
| --- | --- |
| Address | `mqtt.thecavespace.net`, `10.0.70.202`, TCP `1883`; plain MQTT without TLS |
| Allocation | MetalLB pool `mosquitto`, bound to the `mosquitto` Service in its namespace |
| Allowed sources | Camera `10.0.50.190`, the Home Assistant worker `10.0.70.12` and the Sunshine PC `10.0.80.127` (TCP `1883` only), in the Service source ranges and the Cilium pod policy; the camera also in the router |
| Router | Terraform rule `camera-mqtt`: only `10.0.50.190` to the VIP on TCP `1883`, with stateful replies; the PC is in Admin, which `admin-servers` already lets reach Servers |
| Users | `home-assistant` reads and writes every topic; `front-door-camera` writes `doorview/front-door-camera/#` and its own `sensor`, `binary_sensor` and `event` discovery topics, and reads only `doorview/front-door-camera/live/set`; `windowspc-01` (HASS.Agent, see [Moonlight console](#moonlight-console)) reads and writes only `homeassistant/+/windowspc-01/#` and `hass.agent/+/windowspc-01[/#]`; `mqtt-bazzite` (the sleep service of Bazzite, the same PC's Linux boot, so from the same address) reads and writes only `homeassistant/+/mqtt-bazzite/#` and `mqtt-bazzite/#` |

Anonymous access is disabled. The password file is the SealedSecret
`mosquitto-secret` (key `passwd`) in `apps/mosquitto/sealed-secret.yaml`; the pod
stays in `CreateContainerConfigError` without it. To create or rotate it, generate
the file locally with `mosquitto_passwd` (`-c` for the first user; avoid `-b` outside
a throwaway shell) and seal a Secret with `stringData.passwd` through
[Sealed Secrets Web](../system/sealed-secrets-web/README.md). Keep the camera
password for the camera's own configuration; never commit it.

To add a user to the existing file without touching the other key of the Secret
(`wake-pattern`), start from the live file, add the user with a password prompt, and
seal only that key:

```bash
kubectl -n mosquitto get secret mosquitto-secret -o jsonpath='{.data.passwd}' | base64 -d > passwd
mosquitto_passwd passwd <user>
kubeseal --controller-namespace sealed-secrets --raw --scope strict \
  --namespace mosquitto --name mosquitto-secret --from-file=passwd
rm passwd
```

Replace `encryptedData.passwd` in `apps/mosquitto/sealed-secret.yaml` with the output,
commit it, and after the sync run `kubectl -n mosquitto rollout restart deployment/mosquitto`.

#### Motion snapshots

After motion the camera publishes a 1920 by 1080 JPEG (about 120 to 170 KB, up to about
250 KB at higher quality) to
`doorview/front-door-camera/snapshot`, which its ACL already allows. Home Assistant
declares a `mqtt` `image` entity for that topic in `apps/home-assistant/config/packages/front_door.yaml`
and does not call the camera: Home Assistant opens no connection to IoT for this, so
the router needs no rule and the camera's web interface, which grants root to any
login, stays unreachable. The entity is declared by hand because the ACL permits no
`homeassistant/image/...` discovery topic; leave the camera's write rules as they are.

The broker's `max_packet_size` is 524288 bytes (512 KiB), about twice the largest
expected picture. It is the only size limit set: `message_size_limit`,
`max_inflight_bytes` and `max_queued_bytes` default to unlimited, and the broker holds one
retained message per topic with persistence off, so the 64Mi pod limit is ample. A
larger packet is rejected and disconnects the camera, so raise the limit before the
camera sends bigger pictures. Home Assistant's MQTT client and `image` entity set no
size limit that matters at this size, and the phone's attachment limit for images is
far above it (about 10 MB, from third-party sources; Apple's table was not checked).
The broker reads its configuration at start: after syncing a change run
`kubectl -n mosquitto rollout restart deployment/mosquitto`; the camera reconnects and republishes.

The automation `front_door_person_detection` reacts to `Motion` turning on (the camera
reports its PIR). If the image entity has not updated within 5 seconds before the motion,
it waits up to 20 seconds for it, then asks the person detector about the picture. Only
a person sends a phone notification through the mobile app, with the image; a working check
that finds nobody sends nothing and moves the picture into the archive's `no-person`
folder, out of the [Door events panel](#door-events-panel). A check that did not
answer, or a picture that never arrives, is reported instead of staying silent. Motion
during a run queues up to five more. The phone downloads the image from Home Assistant
through `/api/image_proxy/`, which requires its login. Tapping a notification opens the
[Door events panel](#door-events-panel).

A second automation, `front_door_snapshot_archive`, saves the picture that follows each
motion to `/config/media/front-door/YYYY-MM-DD_HH-MM-SS.jpg` on the Home Assistant PVC,
named by the time the image arrived in Home Assistant's configured time zone, using the
`image.snapshot` action; it needs no token or secret. It is independent of the
alert, so a failed write (full disk, permissions) is only logged under
**Settings > System > Logs** and never delays or suppresses the alert.

The camera publishes snapshots with the MQTT retain flag, so Home Assistant receives
the last picture again after every restart or broker reconnect, and the image entity
cannot tell it from a new one (Home Assistant exposes no retain flag to automations). The
archive therefore saves a picture only when `Motion` turned from `off` to `on` and the
image was updated within 5 seconds before or 20 seconds after it, the rule the
notification uses. A replay is preceded by `unavailable`/`unknown` and does not start
the automation, and the broker keeps no retained messages across its own restart.
Failure modes: a picture that arrives more than 20 seconds after motion, or without a
motion event, is not archived; a replay within that window after a real motion would
be saved again under its own, equally recent, name; two motions sharing one picture
rewrite one file.

**Person detection.** The `person-detector` container in the Home Assistant pod
(OpenVINO Model Server with the TensorFlow model Faster R-CNN Inception v2, trained on
COCO) finds people in the archived snapshot; a person it reports at 50 % or more counts.
The pod is on the host network, so the detector listens on `127.0.0.1:8089`, which every
host-network process on the node can reach without a login. Home Assistant runs a
templated shell command without a shell, so `front_door_person_detect` only starts
`/config/bin/front-door-person-detect.py` (the `home-assistant-bin` ConfigMap) with the
file as its argument; the script accepts only an archive file name, waits in tenths of a
second until the file's size is stable, decodes the picture, sends its pixels and prints
the people found as JSON. In the same way `front_door_snapshot_set_aside` starts
`/config/bin/front-door-no-person.sh`, which accepts only an archive file name and moves
that file into `/config/media/front-door/no-person/`. The automation names the file once,
before the check, so a picture that arrives during the check is never the one moved. The
container runs as user 65532 with group root (the provisioner creates its volume for
`root:root`, mode `0770`), a read-only root filesystem, no capabilities, no secrets and no
mount of `/config`. It uses about 0.7 GB and answers in about a second.

The model is on the `home-assistant-person-detector-model` claim. The container's start
script (`apps/home-assistant/person-detector/start.sh`) checks its SHA-256 on every
start and downloads the 149 MB TensorFlow archive only when the file is missing or damaged, so a
restart needs no internet access. While the download fails, the container keeps running
and tries again every minute; the automation reports that the check did not answer, and
`kubectl -n home-assistant logs deploy/home-assistant -c person-detector` shows why.

`front_door_person_detection` is the only door notification. A person turns
`binary_sensor.front_door_person` on for a minute and sends "Person at the front door"
with the picture; a working check that finds nobody sends nothing and moves the picture
into `no-person` (a failed move leaves it listed). A check that did not answer, whose
picture stays listed, or a picture that never arrived although the last one is older than 35 seconds,
is reported; a movement within 35 seconds of a picture is not, because the camera takes
at most one picture per 30 seconds while its PIR reports every movement.

The camera sleeps and is online for about a minute per wake-up, so its own entities are
unavailable most of the time. `sensor.front_door_camera_battery_last_known` (a
trigger-based template sensor) keeps the last battery reading, and the low-battery alert
watches it (below 20 % for ten minutes, once per crossing).

The first start pulls a 0.5 GB image, during which the pod stays pending; a detector
container that keeps crashing makes the pod not ready, so look at
`kubectl -n home-assistant get pods` first when Home Assistant is unreachable after a
change here.

The directory is a Home Assistant media folder (`media_dirs: front_door`), so the
pictures are in **Media > My media > front_door** and under `/media/front_door/` only
for a logged-in user. Never store them in `/config/www`: its `/local/` URL is served
without authentication. Every Home Assistant user, not only administrators, can open
the archive, and it is a record of who came to the door; keep access to Home Assistant
and its PVC limited accordingly. Defining `media_dirs` replaces the default `local`
folder, which this deployment does not mount. The directory must exist when Home
Assistant starts, otherwise the core configuration is invalid and Home Assistant starts
in recovery mode, so the deployment's init container creates it.

Snapshots older than 90 days, and those in `no-person` older than 14 days, are deleted
by `front_door_snapshot_retention` at 04:15 and when Home Assistant starts, through the
`front_door_snapshot_cleanup` shell command; change `retention_days` (pictures with a
person, and those whose check failed) or `no_person_days` there to change them. A
picture the detector got wrong (a missed person) is therefore only kept for 14 days:
look for it in **Media > My media > front_door > no-person** and move it back to
`/config/media/front-door/` to keep it with the others. The command runs `find` only in
`/config/media/front-door` and `/config/media/front-door/no-person`, at depth one each,
on regular files named like the snapshots (never symlinks or other names), so an empty
or missing directory is not an error and nothing outside the archive is touched. Files can live up to a day longer than the
retention. The archive adds about the size of each picture (150 KB at 1920 by 1080, up
to 250 KB) per motion, so it holds roughly 150 KB times motions per day times 90: 50
motions a day come to about 700 MB, far below the 32Gi volume. The age is the file's
modification time, which is when the picture was saved and matches the time in its name.

The archive is excluded from the K8up backup of `home-assistant-data-nvme`
(`excludePaths` in `system/backups/values.yaml`): backing it up would keep deleted
photos of the door in the restic repository for up to three months, the longest
monthly retention, so a photo could outlive the 90-day retention by that long. The
90 days therefore apply only to the live volume. Consequently a restored Home
Assistant starts with an empty archive. To clear it early, delete the files in
**Media** (the delete action) or run
`kubectl -n home-assistant exec deployment/home-assistant -- sh -c 'rm -f /config/media/front-door/*.jpg /config/media/front-door/no-person/*.jpg'`.
Deleting the directory itself needs a pod restart.

The automation notifies the `iphone_bart` mobile app (`notify.mobile_app_iphone_bart`);
a different or additional phone needs its own service name (Developer tools > Actions,
filter `mobile_app`). The entity ids are `binary_sensor.front_door_camera_motion` and
`image.front_door_camera_snapshot`; the image id follows from the entity name, so
confirm it in Developer tools > States after the first sync. `configuration.yaml` is
mounted with `subPath` and the packages are read at start, so after syncing run
`kubectl -n home-assistant rollout restart deployment/home-assistant`; the sync of a
change to the init container restarts the pod itself. Then check that Home Assistant
did not start in recovery mode and that **Developer tools > Actions** lists
`image.snapshot`, trigger a motion, and confirm a JPEG in **Media > front_door**
whose name matches your local time (the time zone is set in **Settings > System >
General**).

Roll out in this order, reviewing each step: apply the UniFi Terraform plan (DNS
record and `camera-mqtt`), then sync `app-namespaces`, the `applications` project
(`system/argocd`), `metallb-config` and the network policies, which are all manual.
The ApplicationSet then creates the `mosquitto` application. Add the Home Assistant
MQTT integration in the UI: broker `mqtt.thecavespace.net`, port `1883`, user
`home-assistant`.

```bash
kubectl -n mosquitto get pods,service
kubectl -n mosquitto logs deployment/mosquitto
```

An init container copies the password file and ACL into memory-backed storage owned by
the broker, because Mosquitto refuses the symlinks that Secret and ConfigMap volumes
use. Rotate a password by regenerating the file, resealing it, committing the result and running
`kubectl -n mosquitto rollout restart deployment/mosquitto`; then update the
camera's configuration. The broker keeps no persistence, so a restart drops
retained messages. The camera republishes its discovery and state when it
reconnects.

The password crosses the IoT VLAN unencrypted, so treat it as low-value and unique
to this broker. Verify two assumptions on first use, because they depend on the
live cluster: that Home Assistant, which uses host networking, can reach the VIP
from its worker, and that the camera's address survives to the pod under
`externalTrafficPolicy: Local` so that the pod policy matches it.

##### Door events panel

Tapping a door notification, or **Door events** in the sidebar, opens
`/front-door-gallery`, a panel with two tabs. **Events** lists the archived snapshots
with a person (and those whose check failed) as events, newest first, grouped by day,
each with its time, its kind (today only **Person**) and the picture. It lists only the
files of the archive itself, never a folder, so the pictures in `no-person` are not
shown. Tapping a picture opens it full size; swipe or use the
arrows to move between events. The first page holds the 30 newest events and **Show
older events** adds 30 more; the drop-down lists every day in the archive with its event
count and shows that day only. **Live** is described under [Live view](#live-view).

- `panel_custom` in the `front_door` package (`apps/home-assistant/config/packages/front_door.yaml`)
  registers the panel (visible to every user, not only administrators). Its `config` holds
  the card's `sources` and `page_size` and the entities of the Live tab. The URL path needs
  a hyphen, so changing `url_path` changes the notification URL.
- `apps/home-assistant/config/www/front-door/front-door-events-card.js` is the card, a
  custom element written for this repository. It lists `media-source://media_source/front_door`
  through the `media_source/browse_media` WebSocket command. The time of an event is
  the time in the file name, which is Home Assistant's time zone, shown as written
  whatever the zone of the phone; it is when the picture arrived, not the motion
  itself. Each picture is resolved through `media_source/resolve_media` only when it is
  within about 400 px of the screen, which returns a signed
  `/media/front_door/...?authSig=` URL valid for 24 hours; **Refresh** signs them again.
  Without a login (or with a tampered signature) the same path returns 401.
- Home Assistant has no thumbnails for media files, so a tile is the full picture
  (100 to 250 KB). The first screen loads about a dozen of them and the rest load as
  you scroll, so a page costs a few megabytes on mobile data, not the whole archive.

**Why a panel and not a card on a dashboard.** Observed in the Companion app on iOS: a
dashboard with `type: custom:front-door-events-card` showed only "Configuration error"
after a pull-down refresh (a full page reload), though the browser and the 3-dot
**Refresh** worked. Home Assistant draws that text for a card whose element is not yet
defined (the message is shown only in the editor preview). Loading the script as a Lovelace
resource did not help; a custom panel does, because Home Assistant loads its module
before it creates the element (confirmed by the owner on the phone). The media browser was
tried as a fallback and its thumbnails did not load. The cause of the failing dashboard
card was not found; the explanation above is read from the frontend's code and the
symptoms.

The card is delivered through a ConfigMap that Kustomize generates from that file (see
[Home Assistant content](#home-assistant-content)); its name carries a content hash, so a
change to the card rolls the pod on sync. `/local` serves `/config/www` without
authentication, so the card's directory (`/config/www/front-door`, a read-only mount of a
ConfigMap, not the PVC) holds only that script, which contains no data and loads nothing
from the internet; pictures never go there. The panel's `module_url` loads it. Home
Assistant caches `/local` for 31 days, so the URL ends in `?v=` plus the first 16 hex digits
of the script's SHA-256, which a test checks: after editing the card run
`sha256sum apps/home-assistant/config/www/front-door/front-door-events-card.js | cut -c1-16`
and put the result in `config/packages/front_door.yaml`.

Why a card of our own: built-in cards cannot do this. `picture` and `picture-entity`
do not resolve `media-source://`, markdown templates cannot list files or sign URLs
(the `/media` URL needs a signature that only the WebSocket API gives, and an image
tag cannot send a bearer token), and the logbook shows no pictures. A sensor that
lists files (`command_line` or `folder`) would still leave the signature problem or
force the pictures into `/local`.

Community cards were read about, not run against this Home Assistant version:
`TarheelGrad1998/GalleryCard` parses the date from the file name, but its author
archived it in 2024 with no licence and it shows one picture with a strip of
thumbnails, not a list by day (its date search needs date-named folders);
`pennisiandrea/media-explorer-card` and `markaggar/ha-media-card` are maintained and
MIT-licensed, but are a folder browser and a slideshow viewer, with no event time, kind or
day grouping. Any of them would also be a third-party bundle running with the full
session of the logged-in user, which would have to be pinned by SHA-256, shipped by an
init container and reviewed again on each update; a card the repository owns is small
enough to review. The cost is that this card is ours to maintain when Home Assistant's
frontend changes; it uses only `callWS`, `hassUrl`, `locale` and `config.time_zone`.

To add a kind of event (for example a doorbell button): give it its own media folder
under `media_dirs` and an archive automation like `front_door_snapshot_archive` that
names the files `YYYY-MM-DD_HH-MM-SS.jpg`, extend `front_door_snapshot_cleanup` and
`excludePaths` in `system/backups/values.yaml` to that folder (the retention and the
backup exclusion only know `front-door`), then add a `sources` entry with a `label`,
an `icon` and the `media_content_id` to the `sources` of the panel's `config`. The card
merges all sources by time.

After syncing run `kubectl -n home-assistant rollout restart deployment/home-assistant`
unless the pod was recreated by the sync (a change to the card or the package is),
then open `/front-door-gallery` while logged in, check that **Door events** is in the
sidebar and trigger a motion to see the notification open it. Check the pictures are
private with `curl -sk -o /dev/null -w '%{http_code}' https://ha.thecavespace.net/media/front_door/<file>.jpg`,
which must print `401`.

Limits: the whole listing is read each time the panel opens, about 300 bytes per
picture, so 50 motions a day for 90 days (4500 files) is 1.4 MB of JSON before WebSocket
compression and took about 0.2 s to build in a test; a much busier camera would
warrant subfolders per month. The event list is not live: it updates on open, on
**Refresh** and when the page becomes visible again. Anyone with a Home Assistant login
sees every picture, as in the Media browser. The panel was exercised in Chromium and
WebKit with a mock `hass` and by the owner in the iOS Companion app, including a
pull-down reload.

##### Home Assistant content

What Home Assistant does is kept apart from how it runs, so that it can move to a
repository of its own when it grows.

- **Platform, owned here:** `configmap.yaml` (`configuration.yaml` with the URLs, the
  media folder `media_dirs`, the HTTP server and the UI-managed automation, script and
  scene files), `deployment.yaml`, TLS, routes, network policies and backups. The init
  container that creates the media folder stays with it.
- **Content, in `apps/home-assistant/config/`:** the layout of Home Assistant's `/config`.
  `packages/` holds one file per feature (`front_door.yaml`: camera image, automations,
  retention, the panel registration; `moonlight_console.yaml`: the
  [Moonlight console](#moonlight-console) webhook) and `www/<name>/` the scripts of custom cards. `configuration.yaml` loads the packages with
  `homeassistant.packages: !include_dir_named packages`; Home Assistant merges each
  package's keys into the configuration, so a new feature is a new file and no edit to the
  platform. A package cannot hold the `homeassistant` key, which is why `media_dirs`
  stays in `configuration.yaml`.
- **Delivery:** each folder of `config/` becomes one ConfigMap through a `configMapGenerator`
  in `kustomization.yaml` and is mounted read-only at the same path under `/config`
  (`/config/packages`, `/config/www/front-door`). A test fails
  if a file in `config/` is not listed in a generator or its folder is not mounted at the
  matching path. Names carry a content hash, so a change rolls the pod. Only
  `config/www/` is served without authentication (`/local`), so put nothing there but
  scripts.

To move the content to its own repository: copy `config/` as its root, keep the folder
names, and have an init container clone it at a pinned commit into `/config` (or a
`git-sync` sidecar at that commit) instead of the generators, which are limited to 1 MiB
per ConfigMap. Home Assistant reads packages at start, so a new commit
needs a pod restart, as it does today. Secrets stay in SealedSecrets in this repository
either way.

#### Live view

The **Live** tab of the **Door events** panel (`/front-door-gallery`) shows the door on
demand: **Start** makes the camera send a 640 by 360 JPEG up to twice a second for about
30 seconds, then it stops by itself. These are frames, not video, and they travel over
MQTT like the snapshots, so Home Assistant never connects to the camera and its web
interface, which grants root to any login, stays unreachable.

| Topic | Direction | Payload |
| --- | --- | --- |
| `doorview/front-door-camera/live/set` | Home Assistant to camera, QoS 0, **not retained** | `ON` starts or renews the 30 seconds, `OFF` stops; the camera ignores retained messages |
| `doorview/front-door-camera/live` | camera to Home Assistant, QoS 0, not retained | raw `image/jpeg`, about 10 to 25 KB, at most twice a second and only while the view is on |
| `doorview/front-door-camera/live/state` | camera to Home Assistant, **retained** | `ON` or `OFF`, what the camera is doing |
| `doorview/front-door-camera/availability` | camera to Home Assistant, retained | `online`, or `offline` from its last will |

The camera's ACL gained exactly one read rule, `topic read doorview/front-door-camera/live/set`,
so that it can receive the command; it still reads nothing else, and a wildcard
subscription gets nothing more because the broker checks the filter against the rule. Its
write rules are unchanged. The broker reads the ACL at start, so after syncing run
`kubectl -n mosquitto rollout restart deployment/mosquitto`; until then the camera is not
granted the command and **Start** does nothing. The camera
reconnects by itself. Then check Home Assistant: a change to the package or the card
rolls its pod on sync, otherwise run
`kubectl -n home-assistant rollout restart deployment/home-assistant`. Roll out in this
order: sync, restart the broker, let Home Assistant restart.

What `apps/home-assistant/config/packages/front_door.yaml` declares, all by hand for the
same reason as the snapshot (the ACL allows no discovery topic for them):

- `image.front_door_live`, an MQTT `image` of the frames. It is **not**
  `image.front_door_camera_snapshot`: the notification and the archive follow that one, so
  a frame can never be sent to the phone or saved.
- `switch.front_door_live_view`: command topic `.../live/set` with `ON`/`OFF`, no retain,
  QoS 0, state from `.../live/state`, `optimistic: false`. A switch rather than a button
  because it shows what the camera reports: if the camera does not answer, or has not yet
  got the new ACL, it stays off instead of pretending. The iOS app shows it like any
  other switch. The panel does not use its toggle but two explicit buttons, **Start**
  (`switch.turn_on`, which sends `ON` again while the view runs, so it renews the 30
  seconds) and **Stop** (`switch.turn_off`); a toggle could not renew. Leaving the tab
  sends `OFF` if the view is on.
- `binary_sensor.front_door_camera_online`, the availability topic read as a state, which
  is what the card uses to say that the camera is offline and to hide the buttons. The
  live entities deliberately have no `availability` of their own: in Home Assistant
  2026.10.4 a YAML entity with one stayed `unavailable` after every restart, because the
  retained `online` was not applied to it, while a state topic is read correctly at
  start and after the camera's last will.
- The Live tab of the card shows one of three things: the offline message, the frame of
  `image.front_door_live` while the switch is on, or "Live view is off". The frame exists
  only while the view is on, so it never shows an old frame as if it were live and nothing
  is fetched while it is off; the buttons come first so that they do not move when the
  picture appears. Its entities are in the panel's `live` configuration, which a test
  checks against the MQTT entities. A frame is requested again when the image entity's
  state (the time of its newest picture) changes.
- `recorder` excludes `image.front_door_live`. The state of an image entity is the time of
  its last update, so up to two database rows a second while the view runs (the picture
  bytes are never stored); excluded, a 30 second view leaves none. The access token that
  the entity rotates every five minutes is an attribute of the live entity and is not recorded either.

Why the card follows the frames: the `picture-entity` card appends the entity's state to
the picture's URL (`/api/image_proxy/image.front_door_live?token=...&state=<time>`), so
each frame is a new URL and the browser loads it. Measured in Chromium emulating a phone
against the pinned Home Assistant image and a simulated camera sending generated frames
every 500 ms, the browser loaded every frame (about 1.8 a second, never a gap over
0.6 s), with no long task and no dropped animation frame even with the CPU throttled four
times, about 3 % of the main thread and no growth in memory or DOM nodes; a view ended 30
seconds after the last `ON`, and `OFF` ended it at once. The first frame after a Home
Assistant restart can show a broken picture for under a second (the image has no data
yet, the proxy answers 500) and logs one error. This was not tried in the iOS Companion
app, so confirm there that the picture updates, and that the frames stay smooth on mobile
data (about 40 KB a second).

Frames are private: they exist only in Home Assistant's memory and are served from
`/api/image_proxy/`, which needs the login or the entity's token (`403` without one);
nothing goes in `/config/www` or `/local`, which holds only the events card. They are not
archived: `front_door_snapshot_archive` saves the snapshot entity on a Motion change and
never looks at the live entity, which a test checks. The risks are on the broker side:
anyone who may write to `.../live/set` can start a view, which is why only Home
Assistant and the camera have broker credentials and the router lets only them reach it;
the camera may also write that topic (its `doorview/front-door-camera/#` rule), which is
harmless because it only commands itself. A view costs the camera power and the camera's
Wi-Fi link, and ends by itself, so a forgotten tab cannot keep it running.

The camera's daemon must publish `OFF` on `.../live/state` when it starts and when it
exits cleanly: a retained `ON` left by a crash would make the card show a live view that is
not running (with the last frame) until the next start. A view that the camera cannot
start leaves the switch off and the card on "Live view is off".

This needs a daemon on the camera that implements the table; nothing here starts one.
After rollout, open `/front-door/live` on the phone, tap **Start**, watch the picture
update, wait for it to end, and stop the camera's connection to see the offline message.
Check the frames are private with
`curl -sk -o /dev/null -w '%{http_code}' https://ha.thecavespace.net/api/image_proxy/image.front_door_live`,
which must print `403`.

An action in the door notification that starts the view and opens it was left out.
On iOS a notification action either opens a URL (`URI`) and sends Home Assistant no
event, or sends the `mobile_app_notification_action` event and does not open the app, so
doing both takes a workaround, and there are reports that `URI` actions open the default
dashboard instead of the given path on current iOS. The notification opens the panel
(`/front-door-gallery`); switch to its **Live** tab and tap **Start**.

### Moonlight console

The MoonlightOS client (a TV kiosk on Skylab in Home, `skylab.thecavespace.net`) makes one
button out of the game pad: when it wakes, the Sunshine PC (`windowspc-01`, Admin) wakes
and the LG TV comes on showing the client's HDMI input; when it sleeps, the TV may turn
off and the PC go to sleep. The client and `apps/home-assistant/config/packages/moonlight_console.yaml` share
this contract:

- The client sends `POST https://ha.thecavespace.net/api/webhook/<id>` with the JSON
  body `{"event": "wake"}` after every resume and at boot, and `{"event": "sleep"}`
  before suspend and power-off, with a timeout of about 3 seconds and no retry that
  delays sleep. Home Assistant answers `200` whether or not it acted.
- The client sends the TV's Wake-on-LAN magic packet itself, as a broadcast in Home,
  before the `wake` call. Home Assistant never turns the TV on.
- On `wake`, Home Assistant presses `button.windowspc_01_wake_on_lan`, waits up to 90
  seconds for `media_player.lg_c4` to come on, then selects the client's input (and
  once more after five seconds if the TV ignored it). A TV that does not come on is
  logged as a warning under **Settings > System > Logs**. A newer call cancels one that
  is still waiting.
- On `sleep`, it turns the TV off only when `input_boolean.moonlight_console_tv_off_on_sleep`
  is on and the TV still shows the client's input. Then, when
  `input_boolean.moonlight_console_pc_sleep_on_sleep` is on, it waits 15 seconds and,
  for whichever system the PC runs, presses its agent's sleep button if its last-input
  sensor shows no input since 5 seconds after the call: `button.windowspc_01_sleep` and
  `sensor.windowspc_01_lastactive` on Windows, `button.mqtt_bazzite_sleep` and
  `sensor.mqtt_bazzite_lastactive` on Bazzite. The other system's agent is unavailable
  and skipped. A `wake` within the 15 seconds cancels it.
  Input at the PC, or from another device streaming from it, keeps the PC awake; a
  stream from another device that sees no input for those 15 seconds does not. Both
  agents report the sensor every 10 seconds, so input in the last few seconds of the
  wait can be missed. When the
  PC is left awake, the logbook says why. Both options start off; they are switched
  in the UI and survive restarts.

**The webhook ID** is the only credential: anyone who can reach Home Assistant and knows
it can run the automation, through the Home gateway (Home, Admin, WireGuard) or directly
on the worker's port `8123` (Home, Admin, WireGuard and n8n). It is also in the request
path, so the Home proxy's access log, and with it Loki and anyone who can query Loki in
Grafana, holds it; rotate it if it leaks. It is the key
`moonlight-console` of the SealedSecret `home-assistant-webhooks` in the
`home-assistant` namespace, read into `MOONLIGHT_CONSOLE_WEBHOOK_ID` and by
`!env_var` in the package. Generate it with `openssl rand -hex 32`, seal it with the
`seal-secret` skill as `apps/home-assistant/sealed-secret.yaml`, add that file to
`resources` in `kustomization.yaml` and to the `.gitleaks.toml` allowlist (until then
ArgoCD never applies it), and give the same value to the client's private Ansible
inputs. The variable is optional, so Home Assistant starts
without the Secret; the package then falls back to a public placeholder that its
condition rejects (a real ID has at least 32 characters). Home Assistant reads the
variable at start only: after sealing or rotating, sync and run
`kubectl -n home-assistant rollout restart deployment/home-assistant`.

**`local_only`** holds through the gateway: the Home proxy uses the TCP peer as the
client address and appends it to `X-Forwarded-For`; Home Assistant trusts only the pod
network and loopback as proxies and takes the rightmost untrusted entry, so it sees the client's own
address and a header forged by the client cannot change it. A direct connection to
`8123` is judged by its own peer address, except from pods (n8n and
`cloudflared`), which are inside `trusted_proxies` and could set any header. Cloudflare adds
the internet client's address the same way, so `local_only` is what keeps enrolled devices
outside the home from calling the webhook; keep it on every webhook that should only work
at home. It admits any private address, so at home it is a second check behind the
gateway's source ranges, not a restriction to the client. The router rule `home-ha-https` lets Home reach
the gateway VIP on TCP `443`, and the certificate is publicly trusted.

**Wake-on-LAN across VLANs.** A magic packet broadcast does not leave its VLAN, and the
gateway does not forward directed broadcasts (UniFi exposes no setting for it), so the
TV, in Home with the client, is woken by the client. The PC is woken by a routed unicast
packet: the router rule `ha-windowspc-wol` lets the worker send UDP `9` to the PC's
reserved address in Admin, and the Wake on LAN button (set up in the UI with the PC's
MAC, its reserved address as the broadcast address and port `9`) sends it there. The
Moonlight client sends the same packet to UDP `9` and `47998` (`home-sunshine-udp`
admits the latter). A routed packet leaves the gateway only if the gateway can resolve
the PC's address, and the PC's Realtek RTL8125 does not answer ARP in S3, with ARP
offload on and with drivers 10.68 and 10.80: within a minute of the PC going to sleep
the gateway's entry is `INCOMPLETE` and the packets are dropped, while a packet from a
device in Admin that still has the PC cached wakes it in about 10 seconds. The
[UCG-Fiber runtime watchdog](../infra/unifi/docs/ucg-runtime.md) therefore keeps a
permanent ARP entry for the PC on the gateway; with it, the client woke the PC in 8
seconds. Nothing in Servers or Home can broadcast in Admin.

On the PC, enable Wake-on-LAN in the BIOS and on the adapter, wake from sleep rather
than shutdown, and keep hibernation off. In an elevated PowerShell (the adapter name is
in `Get-NetAdapter`):

```powershell
Set-NetAdapterPowerManagement -Name '<adapter>' -WakeOnMagicPacket Enabled
Get-NetAdapterPowerManagement -Name '<adapter>' |
  Format-List ArpOffload, NSOffload, WakeOnMagicPacket, WakeOnPattern
powercfg /devicequery wake_armed     # the adapter must be listed
powercfg /a                          # Standby (S3) must be available
powercfg /change hibernate-timeout-ac 0
```

In Device Manager, the adapter's *Power Management* tab must have *Allow this device to
wake the computer* and *Only allow a magic packet to wake the computer* ticked; with
*Wake on pattern match* on, ordinary traffic to the PC wakes it too. Localised drivers
name the *Advanced* options differently; the PowerShell output is the reference.

To check the whole path, put the PC to sleep, wait at least two minutes, then on the
gateway `ip neigh show <PC address>` must still say `PERMANENT`, and
`button.windowspc_01_wake_on_lan` in Home Assistant (or the client) must wake the PC
within a few seconds. To see whether a sleeping PC answers ARP at all, from a Mac in
Admin: `sudo arp -d <PC address>; ping -c 3 <PC address>; arp -n <PC address>`
(`(incomplete)` means it does not).

**Putting the PC to sleep.** Home Assistant cannot reach the PC (Servers to Admin admits
only the magic packet), so the PC runs [HASS.Agent](https://github.com/hass-agent/HASS.Agent),
which connects out to the [MQTT broker](#mqtt-broker) as the user `windowspc-01` and
offers its commands and sensors through MQTT discovery. In HASS.Agent's configuration:

- *General*: device name `windowspc-01`. It is part of every topic and of the broker's
  ACL; a different name is refused by the broker.
- *MQTT*: broker `mqtt.thecavespace.net`, port `1883`, no TLS, user `windowspc-01`,
  discovery prefix `homeassistant`. Add the user to the broker first (see
  [MQTT broker](#mqtt-broker)); the password is plain text on the wire, so use one
  that protects nothing else.
- *Commands*: a `WinformsSleep` command named `sleep`, entity type `button`. It calls
  `Application.SetSuspendState(Suspend)`, which suspends to S3; the plain `Sleep`
  command runs `SetSuspendState 0,1,0`, which hibernates when hibernation is on.
- *Sensors*: a `LastActive` sensor named `lastactive`, update interval 10 seconds,
  with *update on resume* off (it moves the cursor after a resume, which reads as input).
- Start HASS.Agent with Windows, for the user who signs in on the PC.

Home Assistant names the entities `button.windowspc_01_sleep` and
`sensor.windowspc_01_lastactive`; rename them to that in the UI if they differ. Both
are unavailable while the PC sleeps. Press the button once by hand and check that the
PC suspends and that the client (or `button.windowspc_01_wake_on_lan`) wakes it again.

**On Bazzite**, the same PC's Linux boot, HASS.Agent does not run; a sleep service
connects instead, from the same address, as the user `mqtt-bazzite`: broker
`mqtt.thecavespace.net`, port `1883`, no TLS. The broker's ACL admits only
`homeassistant/+/mqtt-bazzite/#` and `mqtt-bazzite/#`, so the service must use
`mqtt-bazzite` as its discovery node ID (prefix `homeassistant`) and as the root of its
state, availability and command topics; the broker drops anything else without an
error. It must mark itself offline on `mqtt-bazzite/availability` (retained, with a
last will) so that its entities go unavailable while the PC sleeps or runs Windows. Home Assistant names its entities `button.mqtt_bazzite_sleep` and
`sensor.mqtt_bazzite_lastactive` (unique IDs `mqtt-bazzite_sleep` and
`mqtt-bazzite_lastactive`), which the package uses; rename them to that in the UI if
they differ. A program that inhibits suspend on Bazzite keeps the PC awake after the
press, and the entities stay available.

What is set by hand, outside this repository:

| Where | Setting |
| --- | --- |
| Home Assistant UI | **Wake on LAN** integration for the PC, entity ID renamed to `button.windowspc_01_wake_on_lan` |
| TV | **Turn on via Wi-Fi** under *External Devices > TV On With Mobile*; despite its name it also lets the wired port wake the TV |
| PC | BIOS Wake-on-LAN, adapter wake (magic packet only), sleep instead of shutdown; HASS.Agent as above |
| Mosquitto | the users `windowspc-01` and `mqtt-bazzite` in the sealed password file |
| Home Assistant UI | the two options of the package, on or off |
| UCG-Fiber | `/data/ucg-runtime/static-neighbours` with the PC's address and MAC, and the runtime watchdog installed |
| Client | the webhook ID and the TV's wired MAC in its private Ansible inputs |

Check from the client after rollout:

```bash
curl -sS -m 3 -o /dev/null -w '%{http_code}\n' -X POST \
  -H 'Content-Type: application/json' -d '{"event": "wake"}' \
  "https://ha.thecavespace.net/api/webhook/$WEBHOOK_ID"
```

It prints `200`; the automation's trace (**Settings > Automations > Moonlight console
power > Traces**) shows each step. A wrong ID also prints `200` but leaves no trace.

## Bootstrap and platform changes

Install the tools in [`aqua.yaml`](../aqua.yaml), plus Talos and Ansible with
the Kubernetes Python client. Commands run from the repository root. The `make -C system`
targets use the `homelab-prod` context from the current `KUBECONFIG`, whichever context is
selected; add `KUBE_CONTEXT=NAME` for another cluster. Other commands use the selected
context, so check it first:

```bash
kubectl config current-context
```

Talos names the context of a kubeconfig it generates `admin@homelab-prod`. After a
rebuild, write it under the usual name, replacing the entry with the old CA:

```bash
talosctl -n 10.0.70.11 kubeconfig --force --force-context-name homelab-prod
```

For new Talos machine configurations, use these `talosctl gen config` patch flags
together with `--talos-version v1.11` and `--kubernetes-version` set to the running
version; the default is the newest Kubernetes the client knows. The first flag keeps
the single-document format the patches and the running nodes use. Without it,
`talosctl` 1.14 splits the configuration into many documents, rejects `dns.yaml` and
conflicts with the other patches.
Review node-specific disks and interfaces before applying generated configurations.

| Scope / flag | Patch under `talos/patches/` | Purpose |
| --- | --- | --- |
| Both: `--config-patch` | `cilium.yaml` | Disable the default CNI and kube-proxy |
| Both: `--config-patch` | `network.yaml` | Servers VLAN node addresses and API endpoint |
| Both: `--config-patch` | `dns.yaml` | Replace DNS resolvers using JSON Patch |
| Control plane: `--config-patch-control-plane` | `service-accounts.yaml` | API ServiceAccount issuer and audience |
| Control plane: `--config-patch-control-plane` | `node-control-plane.yaml` | Readable monitoring alias |
| Worker: `--config-patch-worker` | `node-worker.yaml` | Readable monitoring alias |
| Worker: `--config-patch-worker` | `worker-nvme.yaml` | Writable NVMe bind mount for kubelet |
| Control plane: `--config-patch-control-plane` | `logging-control-plane.yaml` | Service and kernel log forwarding |
| Worker: `--config-patch-worker` | `logging-worker.yaml` | Service and kernel log forwarding |

Pass each file as `@talos/patches/<file>`. Keep `dns.yaml` as JSON Patch;
strategic merge appends resolvers instead of replacing them. The API issuer and
audience are independent of node addresses. Generated configurations contain
credentials and must stay outside Git. For recovery, use the
[saved configurations and cluster secrets](talos-etcd-recovery.md) instead of
generating a new cluster identity.

Use the pinned Helm and Kustomize tools; Helm 4 requires Kustomize 5.8 or newer.
Render locally with `kustomize build`, including `--enable-helm` where needed.
Cilium is bootstrap-managed so recovery does not depend on ArgoCD. Once Talos
and the Kubernetes API are ready, install Cilium before ArgoCD:

```bash
make -C system bootstrap-cilium
cilium status --context homelab-prod --wait
make -C system bootstrap
```

Cilium replaces kube-proxy and reaches the API through KubePrism on
`localhost:7445`. Talos has `cluster.proxy.disabled: true`. Keep
`bpf.hostLegacyRouting: true` while CoreDNS uses Talos host DNS. Returning to
kube-proxy requires restoring its Talos configuration and Service handling
before disabling Cilium replacement; a Helm rollback alone is insufficient.

Cilium starts with `allow-localhost: policy`. On a new cluster, a pod isolated by
a policy fails its probes until its kubelet-probe allowance arrives in the same
sync, so sync `network-policies` and `backups` right after ArgoCD's bootstrap.

After namespaces and cert-manager are available, sync the gateway components in
dependency order:

`gateway-api-crds` → `envoy-gateway-crds` → `metallb-crds` →
`network-policies` → `metallb` → `metallb-config` → `envoy-gateway` → `gateways`.

CRD Applications own their definitions separately from controller charts.
Gateway API CRDs and frontend certificates are protected from pruning and deletion.
Frontend certificates must be Ready before `gateways` is synced.
`network-policies`, `cert-manager-acme` and the gateway components require manual sync.
The `argocd-bootstrap` Application syncs `system/argocd/` from `main`
automatically and prunes removed manifests. Deleting an Application's manifest
deletes the Application; those with `resources-finalizer.argocd.argoproj.io`
also delete their resources, except resources annotated `Delete=false`. ArgoCD's
own Helm release (chart version and values in `system/bootstrap.yaml`) changes
only through `make -C system bootstrap`.
Synchronize matching Prometheus Operator CRDs before updating monitoring; see
the [monitoring guide](../system/monitoring/README.md#alerts).

MetalLB is the only VIP allocator and announcer; Cilium L2 announcements and
default LB IPAM are disabled. VIP requests use EnvoyProxy Service annotations.
Gateway `spec.addresses` creates Service `externalIPs` instead. Proxy Services
use `externalTrafficPolicy: Local` to preserve client addresses. MetalLB's node
selectors and `eno1` interface must match replacement nodes; speakers also
override the control-plane exclusion.

Admin wildcard listeners use HTTP/1.1. ArgoCD alone enables HTTP/2 with an exact
frontend certificate, preventing browser connection coalescing between panels.

## Certificates

Cert-manager issues application and gateway certificates through Let's Encrypt
using Cloudflare DNS-01. DNS challenges need public TXT/SOA resolution but no
inbound WAN access. Certificates use rotating ECDSA keys; renewal is scheduled
from the issued lifetime. Staging certificates are for tests and are not browser-trusted.
Public certificates expose their names in Certificate Transparency logs.

`cert-manager-acme` owns the issuers, gateway wildcard certificates and exact
ArgoCD frontend certificate. Application certificates live with their workloads;
the ArgoCD backend Certificate belongs to `cert-manager-ca`.

Envoy verifies backend hostnames against system CAs:

| Backend | HTTPS port | TLS Secret | TLS hostname | Certificate reload |
| --- | --- | --- | --- | --- |
| Home Assistant | `8123` | `home-assistant-backend-tls` | `ha.thecavespace.net` | Reloader restarts HA |
| Crafty | `8443` | `crafty-backend-tls` | `crafty-controller.thecavespace.net` | Native reload |
| ArgoCD | `8080` | `argocd-server-tls` | `argocd.thecavespace.net` | Native reload |
| n8n | `5678` | `n8n-backend-tls` | `n8n.thecavespace.net` | Reloader restarts n8n |
| Grafana | `3000` | `grafana-backend-tls` | `grafana-backend.thecavespace.net` | Native reload every 30 seconds |
| Sealed Secrets Web | `8443` | `sealed-secrets-web-backend-tls` | `sealed-secrets.thecavespace.net` | Envoy watches the Secret volume |

Home Assistant imports `http:` YAML once into `/config/.storage/http`. On a fresh
configuration, verify HTTPS access and confirm the imported settings in
**Settings > System > Network > HTTP server** within five minutes. An unconfirmed
configuration reverts to plain HTTP, breaking Envoy backend TLS and the HTTPS
probes. Later HTTP/proxy changes belong in that UI; YAML changes are ignored
after import. Keep port `8123`, the mounted `/etc/home-assistant/tls/` certificate
and key paths, and the configured trusted proxies. See the
[upstream HTTP configuration guide](https://www.home-assistant.io/integrations/http/).

HA and n8n renewals briefly interrupt those applications. Their Reloader instances
are namespace-scoped and require manual Application sync. ArgoCD ignores only
the reload hash environment variable.
Crafty shares its pod with the game; changing its mount restarts both. Mount TLS
Secrets as whole directories, without `subPath`, so file updates reach the process.

ArgoCD's native gRPC path uses the HTTP/2 `argocd-gateway-grpc` Service; UI,
Dex and gRPC-Web use the normal Service. Grafana's provisioning sidecars call
HTTPS through a loopback alias for its backend name. Prometheus uses that same
name for TLS verification. n8n's editor and webhook routes allow long requests
and WebSockets; direct n8n-to-HA calls use `https://ha-backend.thecavespace.net:8123`.

```bash
kubectl get certificates -A
cmctl status certificate private-home-wildcard -n private-home
cmctl status certificate grafana-backend -n monitoring
```

### Cloudflare token rotation

The `cert-manager/cloudflare-dns01-token` Secret needs DNS Edit and Zone Read for
`thecavespace.net` and nothing more. Do not share Terraform's deployment token with
the cluster: it can turn off the certificate check for
[remote access](#home-assistant-remote-access). Use [Sealed Secrets Web](../system/sealed-secrets-web/README.md) to
seal the `api-token` key for Secret `cloudflare-dns01-token` in `cert-manager`,
without a trailing newline, and save it to
`system/cert-manager-acme/sealed-cloudflare-token.yaml`.

Commit the SealedSecret and sync `cert-manager-acme`. Cert-manager owns temporary
challenge records. The internal CA issuer in `system/cert-manager-ca/` signs only
the Prometheus operator's metrics certificate, `monitoring/prometheus-operator`;
keep its offline key under `.secrets/` with a separate backup. CA rotation requires
distributing the replacement public trust before removing the old CA.

## ArgoCD login

GitHub SSO grants admin access to `bart-kochanowicz`; local admin is disabled.
OAuth uses `https://argocd.thecavespace.net` with callback
`https://argocd.thecavespace.net/api/dex/callback`. ArgoCD server pods must resolve
and reach that address for Dex discovery and signing keys.

Use [Sealed Secrets Web](../system/sealed-secrets-web/README.md) to seal the
`dex.github.clientID` and `dex.github.clientSecret` keys for `argocd-secret` in
`argocd`. Preserve `sealedsecrets.bitnami.com/patch: "true"` on both the
SealedSecret and its Secret template in `system/argocd/argocd-sso-sealed-secret.yaml`.
This patches the OAuth keys without replacing other credentials. Commit it and
sync ArgoCD. For SSO recovery, cluster-admin
access can temporarily enable `admin.enabled` in `argocd-cm` and restart the
server. Disable local admin again after recovery.

## Backups and storage

[Application backups](backups.md) use K8up and encrypted restic repositories on
Houston's SSD. HA, n8n, Grafana and Vault are copied daily without stopping applications;
the Crafty panel is copied weekly. Minecraft ATM10 8.3 has a separate weekly ZIP
backup on the worker's SATA disk; the game stops during that copy.
The backup guide lists sources, schedules, retention, credentials and restore
commands. Application backups have no configured offsite replication; R2 covers
Terraform state only. In-place recovery requires an explicit maintenance window
and protection from ArgoCD self-heal.

`system/backups/values.yaml` selects source claims explicitly. Keep these aligned
with application mounts and manually sync the `backups` ArgoCD Application after
changes.

Namespaces and PVCs have ArgoCD `Prune=false,Delete=false`; ApplicationSets
preserve their resources. Namespace deletion still cascades to workloads and PVCs.
Local-path volumes use `Retain`, directory mode `0770` and application-specific
ownership. Before removing retained data, verify a backup, the PV's node/path and
that no pod uses its PVC. For intentional cleanup, change only that PV's reclaim
policy to `Delete`, then delete its unused PVC; the provisioner removes its directory.

`local-path` reserves the worker's SATA at `/var/mnt/minecraft` for Crafty backups.
Its setup hook rejects other SATA claims; neither storage class provisions on other nodes.
The default class, `local-path-nvme`, stores worker volumes under `/var/mnt/nvme`, sharing Talos's
NVMe `/var` filesystem. PVC sizes do not enforce filesystem quotas; claims
bind when their first consumer is scheduled. The default class applies only
to claims without an explicit storage class; existing claims keep their disks.

Home Assistant uses `home-assistant-data-nvme` (32Gi) and, for the person detector's
downloadable model, `home-assistant-person-detector-model` (1Gi, not backed up); n8n uses `n8n-data-nvme`
(20Gi); Grafana uses
`grafana-data-nvme` (10Gi). These claims use NVMe, and the backups of the data claims
are stored on Houston.

Home Assistant's `configuration.yaml` and its content packages are managed in Git
([Home Assistant content](#home-assistant-content)). Integrations, accounts
and UI-managed automations live on its PVC. An init container creates missing
automation, script and scene files without overwriting existing settings.

Prometheus (50Gi) and Alertmanager (5Gi) also use NVMe. Their StatefulSet claims
are retained on scaling and deletion. Changing claim templates requires pausing
operator reconciliation and recreating the StatefulSets during a maintenance window.

Crafty stores servers, panel configuration, logs and imports in the shared
`crafty-data-nvme` claim (120Gi), mounted through separate subdirectories.
Only `/crafty/backups` uses the SATA-backed `crafty-data` claim. Both are local
volumes; a worker failure makes both unavailable.

The worker requires `talos/patches/worker-nvme.yaml`: Talos exposes `/var/mnt`
read-only to kubelet, so the NVMe directory needs its own writable bind mount.
For an existing worker, apply during a maintenance window; kubelet restarts:

```bash
talosctl -n 10.0.70.12 patch machineconfig \
  --patch @talos/patches/worker-nvme.yaml --mode=no-reboot
```

## Dependency scanning

Run `make validate-dependencies` to scan the root `uv.lock` with the pinned Trivy,
including development and transitive dependencies. `make validate` includes this
check. HIGH/CRITICAL vulnerabilities fail it even when no fix is available;
missing, empty or unanalyzed lockfiles and scanner errors also fail.

The full JSON report is saved to `.cache/dependency-scan/report.json`. The
`Validate` and weekly/manual `Dependency Scan` workflows retain it as the
`dependency-scan` artifact for 14 days, including failed checks. Only the lockfile
is scanned; local environments and credentials are outside this scan's scope.

## Container image scanning

Run `make scan-images` to render application and platform manifests, including
ArgoCD's bootstrap chart, and scan their unique images with the pinned Trivy.
The inventory includes init containers, Helm hooks, custom-resource image fields,
storage helper pods and Prometheus Operator's default config reloader. Scans use
registry images for `linux/amd64`; no cluster credentials or Docker daemon are needed.
Trivy tries the registry mirrors in `.trivy-images.yaml` before the source registry.

Reports include HIGH/CRITICAL vulnerabilities with available fixes. A fixable
CRITICAL vulnerability or a scan error fails the command after all images have
been attempted. An image that cannot be scanned, for example because its registry
drops the download, is retried after 5, 15 and 45 seconds. Retries stop 15 minutes
into the scan; later images still get one attempt. Inventory/rendering errors and
an empty inventory also fail.

`.trivyignore-images.yaml` tolerates CRITICAL findings that the newest upstream
release still ships. Each entry names the CVE and the exact package versions
(purls) with an expiry date and a reason, recorded in the
[exception register](exception-register.md). Prefer updating the image; when an
entry expires, rescan and either update or renew it after review.

Results are in `.cache/image-scan/images.txt` and `reports/` beneath that directory.
The `Image Scan` workflow runs for relevant PRs, weekly and on manual dispatch;
its `image-scan` artifact retains the inventory and JSON/text reports for 14 days,
including failed scans. `make validate` keeps configuration and secret checks
separate from registry downloads. Talos-managed control-plane/CoreDNS images and
Minecraft JARs are outside this repository's rendered image inventory.

## Scheduled scan issues

When a weekly or manual `Image Scan` or `Dependency Scan` run on `main` fails,
its `report` job opens an issue labelled `scan-failure`, titled
`Scheduled image scan fails` or `Scheduled dependency scan fails`. The issue
lists the failing images or packages and links the run. Later failures update
the issue body and comment with the new run; the next passing run closes it.
Pull request scans report only through their check, and a cancelled run
reports nothing. Overlapping runs report one at a time; the last to finish sets
the issue's state. After fixing a finding, dispatch the workflow on `main` to
close the issue without waiting a week. Only the `report` job may write issues;
it reads the uploaded scan artifact and runs `scripts/scan_summary.py` and
`scripts/scan-issue.sh`.

## Outage alarm

The email **Homelab is silent** means that Alertmanager's signals stopped reaching
the [Cloudflare Worker](../terraform/modules/cloudflare/heartbeat/) for over five
minutes. Assume that no other alert can reach you. A restart of the worker that
takes longer also sends it. Check in this order, over the VPN when away:

1. The VPN does not connect: the power, the router or the internet connection
   failed.
2. `kubectl get nodes` shows the worker `NotReady`: see whether its switch port has
   link in UniFi, and compare with the
   [2026-12-23 postmortem](postmortems/2026-12-23-worker-lost-dhcp-address.md).
3. The nodes are `Ready`: check the pods in `monitoring`, and Alertmanager's log for
   `external-heartbeat` errors.
4. Everything works: look for a silence on Watchdog in Grafana, then at the logs of
   the Worker `homelab-heartbeat` in the Cloudflare dashboard.

**The alarm itself may be broken** when `AlertmanagerFailedToSendAlerts` or
`AlertmanagerClusterFailedToSendAlerts` stays active for the `webhook` integration.
One lost signal is enough to fire them, so after a short internet outage they clear
by themselves within about 20 minutes. Otherwise find the reason in Alertmanager's
log:

| Reason | Repair |
| --- | --- |
| `The silence check is not running` | Check the Worker's cron trigger and logs. New triggers can take 15 minutes to start |
| `The latest email was not accepted` | Find the error code in the Worker's logs, below |
| `500` or another server error | The Worker failed, usually on its database. Read its logs |
| `429` or error `1027` | The account used up its daily Worker requests. They return at midnight UTC |
| A connection error | Alertmanager cannot reach the internet or the address is wrong |
| `401` | The token in `alertmanager-email` differs from `HEARTBEAT_TOKEN` |

`E_RECIPIENT_SUPPRESSED` means that Cloudflare stopped delivering to the address
after a bounce or because an alarm was marked as spam. Remove it under **Email
Service > Email Sending > Suppressions**. `E_RECIPIENT_NOT_ALLOWED` or
`E_RECIPIENT_PLAN_RESTRICTED` means that the address is not confirmed; send the
confirmation link again under **Email Routing > Destination addresses**. The Worker
tries again within an hour.

For the `email` integration, Alertmanager's own emails fail. Error `535` in its log
means that the token in `alertmanager-email` is wrong or revoked. For other refusals,
check the same suppression list and destination address.

Setup, the trial alarm and token rotation are in the
[monitoring guide](../system/monitoring/README.md#outage-alarm).

## Monitoring and credentials

Prometheus collects metrics; Grafana provides dashboards and the Alertmanager
view. [Email notifications](../system/monitoring/README.md) use Cloudflare for incident,
recovery and weekly delivery-check messages. K8up backup alerts cover failures,
missing successes, daily copies older than 36 hours and weekly Crafty panel
copies older than eight days. [Minecraft backup alerts](../system/logging/README.md)
use Crafty logs to detect failures and eight days without a successful copy.

Credentials and state belong in private directories with mode `700`, files with
mode `600`, and encrypted backups. Commit Kubernetes credentials as SealedSecrets.
Terraform state remains sensitive even when outputs are marked sensitive.
Compatibility exceptions are listed in [exception-register.md](exception-register.md).

Back up [SealedSecrets controller keys](sealed-secrets-recovery.md) independently
of the cluster. Without them, Git's encrypted manifests cannot recover credentials,
including the passwords needed to read application backups.

Branch protection requires PRs, resolved conversations, the current `validate`
check and linear history. Force pushes and branch deletion are blocked; required
review approvals are zero. Configuration command:

```bash
CONFIRM_BRANCH_PROTECTION=yes ./scripts/configure-branch-protection.sh
```
