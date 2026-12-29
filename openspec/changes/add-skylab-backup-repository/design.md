# Design

## Context

- Houston runs one REST-server 0.15.0 on `10.0.70.10:8444` for five application repositories. Its role accepts exactly five logins, and systemd admits only the cluster nodes and Houston.
- `--append-only` and `--max-size` apply to a whole server process. K8up prunes through that server, so it cannot be append-only.
- The Talos backup already works locally on Houston: a systemd job with `LoadCredential=`, Debian's restic 0.18.0, completion markers in the journal and a Loki alert.
- Skylab is in Home (`10.0.40.119`). The router denies Home to Servers except for named services.
- *(tried)* marks what was tested on 2026-12-29 with REST-server 0.15.0 and restic 0.18.0: in a disposable Debian 13 container, and for the review of this proposal with the macOS builds.

## Goals / Non-Goals

**Goals:** a compromised Skylab cannot delete or displace the last 30 days of its backups, reach another repository, or use up the applications' storage limit; a backup that stops is noticed.

**Non-Goals:** protection from someone with root on Houston; hiding Skylab's data from Houston; a copy outside the house.

## Decisions

### 1. A second instance instead of a sixth login

The new role `skylab_backup` installs `restic-server-skylab.service`:

| | Applications | Skylab |
| --- | --- | --- |
| Listener | `10.0.70.10:8444` | `10.0.70.10:8445` |
| User | `restic-svc` | `restic-skylab` |
| Data | `backups/restic` | `backups/restic-skylab` |
| Mode | deletion allowed | `--append-only` |
| Limit | 90 GiB | 20 GiB |
| Clients | cluster nodes, Houston | Skylab, Houston |

Deleting a snapshot through an append-only server fails *(tried)*. A separate user and `ProtectSystem=strict` keep a flaw in this process away from the application repositories. The binary, `/usr/local/bin/rest-server`, and the TLS certificate are those that `restic_server` installs; the certificate is read through `LoadCredential=`. An update of either needs `--tags restic_server,skylab_backup`, and otherwise takes effect at the next weekly maintenance, which starts the server again.

Rejected: *a sixth login on the existing server* cannot be append-only, shares the size limit and restarts the applications' endpoint. *SFTP* would give Skylab an account on Houston.

### 2. Retention by age first

`restic forget --group-by host --keep-within 30d --keep-within-monthly 3m --prune`

Skylab sets the time and host of each snapshot, so an attacker can forge them. The test had 40 days of good snapshots, one forged snapshot later on each of those days, and one dated in the future *(tried)*:

| Rules | Good snapshots kept |
| --- | --- |
| 7 daily, 4 weekly, 3 monthly | 0 |
| `keep-within-daily 7d`, `-weekly 1m`, `-monthly 3m` | 1 |
| `keep-within 30d`, `keep-within-monthly 3m` | 31 |

Rules that keep one snapshot per day or week keep the latest one, which can be the forged one. `keep-within` alone keeps everything in its window, and the snapshot dated in the future did not move the window. The cost is about 30 snapshots instead of 14; only changed data takes space.

So the owner has 30 days to notice a compromise and stop the maintenance.

### 3. Maintenance on Houston, with the server stopped

`skylab-backup-maintenance.service` runs on Sundays at 07:00, after the backup at 04:30 and its retries, and after K8up's check and prune:

1. Stop `restic-server-skylab`.
2. `restic unlock`, which removes only stale locks. The lock of an interrupted backup otherwise blocks the check for good *(tried)*.
3. `restic check --read-data`. If it fails, nothing is pruned.
4. The `forget` command above.
5. A check that the newest snapshot not dated in the future is at most three days old.
6. Start the server, also after a failure or a timeout. The success marker follows only when the server runs again.

`TimeoutStartSec=` bounds the job, so a check that hangs cannot keep the server down.

**The server must not run during steps 2 to 4.** Skylab knows the repository password and append-only mode accepts new files at any time. Files uploaded after the check has read the index can claim that good data is also stored elsewhere; the check then passes, and the prune deletes the good data as duplicates *(tried)*. The same files uploaded before the check make it fail *(tried)*.

The two units also exclude each other in systemd: whoever starts the server during maintenance, Ansible included, ends the maintenance as failed instead of running both.

Stopping also corrects the size. The server counts it only at start and through its own writes, so after a local prune it kept refusing uploads until a restart *(tried)*.

When a backup is still running at 07:00, its fresh lock makes the check fail *(tried for the lock)*. The job does not remove such a lock, because a backup that continues after a prune could refer to deleted data. It does not retry either: the alert asks the owner to start it again. A lock dated in the future stays too *(tried)*; the runbook names `restic unlock --remove-all`, allowed only with the server stopped and no backup running.

The restic commands run as `restic-skylab` with `PrivateNetwork=true`, because they parse data that Skylab controls while holding the repository password. Only stopping and starting the server runs as root, in `+` lines of the unit.

Houston therefore stores that password, unlike those of the applications. Append-only mode leaves no other place for pruning. The Talos repository has the same arrangement.

### 4. One router rule

`skylab-backup` allows TCP `8445` from Skylab's reserved address to Houston's, IPv4 only, with stateful replies. Both addresses come from the reservations. Another Home device could take Skylab's address while it is off; TLS and the login still stand in its way.

UniFi puts new policies below the denies, and the provider cannot move them. After the apply, the owner moves the allow and the reply above their denies, and `firewall_policy_order` confirms it. Until then the connection is dropped, which is safe, and the apply and later plans end with an error from that check although both policies exist.

### 5. An alert from the journal

The job writes `SKYLAB_BACKUP_MAINTENANCE_SUCCESS` and its result to the journal, which already reaches Loki. `SkylabBackupUnhealthy` follows `TalosEtcdBackupUnhealthy`: a failure without a later success, or no success for eight days. Severity is `warning`.

A backup that stops just after a maintenance run is reported about nine days later at worst. That is accepted: Skylab shows it at login after three days, and its own phase S7 adds an alert.

ArgoCD syncs the rule from `main` by itself, so the alert is active from the merge until the first maintenance run. The rollout is meant to be one sitting.

## Failure, recovery and data loss

- **Houston is down:** Skylab's job fails and retries; its login shows an old backup.
- **The limit is reached:** uploads fail and existing snapshots stay. The applications are not affected.
- **The SSD fills up:** 90 + 20 GiB plus Garage must fit. The role refuses to install unless the free space covers the unused part of both limits and 10 GiB for Garage and Terraform. Data already stored is not counted twice.
- **The check finds damage:** nothing is pruned and the alert fires.
- **Skylab is compromised:** disable the timer, stop the maintenance, then disable the server. In another order a running maintenance would start the server again. Restore a snapshot from before the compromise, read on Houston. Then start a new repository with two new passwords and keep the old one for restores only, because the attacker knows its password. Many added key files can make restic refuse the right password *(tried)*; the runbook names `--key-hint`.
- **The repository password is lost:** no restore is possible. The owner keeps a copy outside both machines.
- **Houston's SSD is lost:** Skylab's originals still exist. A new repository starts an empty history.

## Migration Plan

1. The owner creates the two passwords in `.secrets/houston-restic/`.
2. Merge. Review, approve and apply the `unifi` plan: exactly two policies to add. Expect the apply to end with the order error; move them above their denies and verify that a new plan is clean.
3. Dry run, then run the Ansible role.
4. The Skylab side runs `restic init` and a first backup.
5. Start maintenance once by hand. The alert clears.

Rollback: run the role with `skylab_backup_state: absent`, then remove the rule and the alert. Without its variables the role changes nothing, like the existing roles, because a normal run of the whole playbook does not pass them. Only `skylab_backup_state: absent` removes its units and credentials, in the order above. The data stays.

## Open Questions

For the owner:

1. Is 20 GiB right for the limit? The free space on Houston's SSD has not been checked.
2. May Houston store Skylab's repository password? Without it, the existing server would have to do the pruning for Skylab, without append-only mode.
