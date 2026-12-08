# UCG-Fiber runtime watchdog

UniFi rebuilds parts of the gateway's network state on its own (firewall reloads,
provisioning, reboots). [`ucg-runtime.sh`](../scripts/ucg-runtime.sh) restores what this
homelab needs on top of it, from one loop every 60 seconds:

| Part | What it keeps | Why |
| --- | --- | --- |
| LEOX management | `/32` address and host route on `eth6`, SNAT towards the ONT | [Netia GPON WAN](wan-netia.md) |
| Static neighbours | a permanent ARP entry per host listed in `/data/ucg-runtime/static-neighbours` | routed Wake-on-LAN to hosts that do not answer ARP while asleep |

Each pass checks the state first and changes it only when it differs, so a pass is a
handful of `ip` and `iptables` reads. Changes are logged under `ucg-runtime`.

## Static neighbours

A magic packet routed to a sleeping host leaves the gateway only if the gateway can
resolve the host's address. The Sunshine PC's Realtek RTL8125 does not answer ARP in S3,
even with ARP offload on, so the gateway's entry fails within a minute of the PC going to
sleep and the packets are dropped. A permanent entry removes that dependency.

The list holds MAC addresses, so it lives on the gateway only, not in Git. One host per
line, `<ipv4> <mac>`; take both from the DHCP reservation (`terraform/unifi`,
`infrastructure_macs` in the private `terraform.tfvars`):

```text
# /data/ucg-runtime/static-neighbours
<windowspc-01 reserved address> <windowspc-01 MAC>
```

The interface is looked up per pass (`ip route get`), so the file does not name it.
A host whose reservation changes needs its line changed too; a wrong MAC sends that
host's traffic nowhere until the line is fixed.

## Install or update

On the UCG-Fiber, as `root`, from a copy of the script:

```bash
mkdir -p /data/ucg-runtime
vi /data/ucg-runtime/static-neighbours
install -m 0755 ucg-runtime.sh /data/on_boot.d/20-ucg-runtime.sh

# Stop the running loop, then start the new one.
[ -f /run/ucg-runtime.pid ] && kill "$(cat /run/ucg-runtime.pid)"
/data/on_boot.d/20-ucg-runtime.sh

# Once, when moving from the former leox-management.sh: its loop ignores SIGTERM.
pkill -KILL -f '^/bin/bash /data/on_boot.d/20-leox-management.sh'
rm -f /run/leox-management.pid /data/on_boot.d/20-leox-management.sh
```

`udm-boot.service` ("UniFi Common") runs every executable in `/data/on_boot.d` at boot;
`/data` survives reboots and firmware updates. After a firmware update, check that the
service still exists (`systemctl status udm-boot`).

## Verify

```bash
cat /run/ucg-runtime.pid && kill -0 "$(cat /run/ucg-runtime.pid)" && echo running
ps -eo args | grep -c '^/bin/bash /data/on_boot.d/20-'   # 1
ip neigh show <host address>          # ... lladdr <mac> PERMANENT
journalctl -t ucg-runtime --since today
```

The LEOX checks are in [Netia GPON WAN](wan-netia.md#verification-and-recovery). To
remove a static neighbour, delete its line and run
`ip neigh del <host address> dev <bridge>`.
