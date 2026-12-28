English | [繁體中文](commands.zh-TW.md)

# Command reference

```text
kvm-vm template list
kvm-vm template show <NAME>
kvm-vm validate (<vm.yaml> | @NAME | --template NAME) [--clone]
kvm-vm create (<vm.yaml> | @NAME | --template NAME) [--console-password-file <path>] [--refresh-image] [--no-start] [--allow-ip-conflict] [--dry-run] [--yes]
kvm-vm list [--managed] [--ips]
kvm-vm status <vm>
kvm-vm identity [--json]
kvm-vm monitor [<vm>] [--managed] [--interval <seconds>] [--count <n>] [--json]
kvm-vm exporter [<vm>] [--managed] [--listen <ipv4>] [--port <port>] [--interval <seconds>] [--timeout <seconds>]
kvm-vm console <vm>
kvm-vm reset-password <vm> --password-file <path> [--enable-console] [--timeout <seconds>] [--dry-run] [--yes]
kvm-vm maintenance preview <vm> [--profile none|balanced | --policy <policy.yaml>]
kvm-vm maintenance status <vm>
kvm-vm maintenance apply <vm> [--profile none|balanced | --policy <policy.yaml>] [--dry-run] [--yes]
kvm-vm maintenance remove <vm> [--dry-run] [--yes]
kvm-vm reinstall <vm> [--os <alias|url|path> | --image-url <url> | --image-path <path>] [--os-variant <variant>]
                      [--console-password-file <path>] [--refresh-image] [--no-start] [--allow-ip-conflict] [--dry-run] [--yes] [--force]
kvm-vm clone <source-vm> (<target.yaml> | @NAME | --template NAME) [--console-password-file <path>] [--no-start] [--allow-ip-conflict] [--dry-run]
kvm-vm delete <vm> [--yes] [--force] [--keep-storage]
kvm-vm snapshot create <vm> [--no-quiesce] [--dry-run]
kvm-vm snapshot status <vm>
kvm-vm snapshot delete <vm> [--yes]
kvm-vm snapshot rollback <vm> [--yes] [--force] [--no-start]
kvm-vm backup check <backup-dir> [--until <checkpoint>]
```

`kvm-vm --help` and `kvm-vm COMMAND --help` show the same options.

- [Before you start](#before-you-start)
- [template](#template) · [validate](#validate) · [create](#create) · [list](#list) · [status](#status) · [monitor](#monitor) · [identity](#identity) · [exporter](#exporter) · [console](#console)
- [reinstall](#reinstall) · [clone](#clone) · [delete](#delete)
- [reset-password](#reset-password) · [maintenance](#maintenance) · [snapshot](#snapshot) · [backup check](#backup-check)
- [When a command refuses to run](#when-a-command-refuses-to-run)

## Before you start

Run kvm-vm as root, for example with `sudo`. It manages the system libvirt
instance (`qemu:///system`) and files under `/var/lib`. Only `validate` works
without root.

Options shared by several commands:

| Option | Commands | Effect |
|---|---|---|
| `--dry-run` | `maintenance apply`, `maintenance remove` | Preview the policy and schedule without contacting the guest. |
| `--dry-run` | `create`, `clone`, `reinstall`, `snapshot create` | Run the checks and stop before changing anything: nothing is downloaded, no disk is changed and no VM is defined. `create`, `clone` and `reinstall` also print the effective definition. When the base image is already on disk, `create` and `reinstall` also reject a `disk_gib` smaller than that image. `clone` rejects a `disk_gib` smaller than the source disk. Dry-run does not download an image in order to measure it. |
| `--no-start` | `create`, `clone`, `reinstall`, `snapshot rollback` | Leave the VM shut off afterwards, for example to inspect `virsh dumpxml` first. |
| `--allow-ip-conflict` | `create`, `clone`, `reinstall` | Downgrade local static IP conflicts to warnings when pre-staging a replacement VM; **requires `--no-start`** (or `vm.start: false`). See [Local duplicate static IP checks](networking.md#local-duplicate-static-ip-checks). |
| `--yes` | `create`, `reset-password`, `maintenance apply`, `maintenance remove`, `reinstall`, `delete`, `snapshot delete`, `snapshot rollback` | Skip the confirmation prompt. Required for changes when there is no terminal, such as in scripts. |
| `--force` | `reinstall`, `delete`, `snapshot rollback` | Power off a running VM first (`virsh destroy`). Without it, a running VM is refused. |
| `--console-password-file` | `create`, `clone`, `reinstall` | Where to write a new console password. Required when the definition has `console_password: true`, and an error otherwise. See [Access and security](access.md#console-password-login). |

`create`, `clone`, `reinstall`, `delete`, `reset-password`, `maintenance apply`, `maintenance remove`
and the `snapshot` commands that change something take a lock, `/var/lib/kvm-vm/state/.lifecycle-lock`, so only one runs
at a time. A command that finds the lock stops at once. If an earlier run was
interrupted, the lock stays; see
[Sequencing and interrupted operations](lifecycle-recovery-safety.md#sequencing-and-interrupted-operations)
before you remove it. `--dry-run` takes this lock as well: it is still a
lifecycle command. If the state directory is not writable, the command stops
with `ERROR:` and does not print a Python traceback. Run it as root.

## reset-password

```bash
sudo kvm-vm reset-password web01 --password-file /root/credentials/web01-new.json --dry-run
sudo kvm-vm reset-password web01 --password-file /root/credentials/web01-new.json --yes
```

Requires a running managed Linux guest, available QGA (`guest-set-user-password` and `guest-exec`), completed cloud-init, and verified SSH key-only policy. Only the non-root management user in the effective definition is reset. For `console_password: false`, explicitly add `--enable-console`; successful reset then saves `console_password: true`. `--dry-run` contacts the guest for read-only checks, never generates a password; `--yes` skips only confirmation. `--timeout` bounds the virsh password RPC (1–300 seconds, default 30); pre-flight checks have separate timeouts. See [Online password reset](access.md#online-password-reset-qga) for security and recovery requirements.

## maintenance

```bash
sudo kvm-vm maintenance preview web01 --profile balanced
sudo kvm-vm maintenance apply web01 --profile balanced --yes
sudo kvm-vm maintenance status web01
sudo kvm-vm maintenance remove web01 --yes
```

`preview` and `--dry-run` only preview on the host. `status` reads live timers and managed service resource settings via the guest agent. Use `--policy` for optional per-timer `resources`. `apply` and `remove` require a running managed VM, guest agent access and confirmation (or `--yes`), take the lifecycle lock and update the effective definition on success. See [Guest maintenance](maintenance.md#manage-existing-vms-from-the-host) for policy syntax, prerequisites and recovery.

## template

List installed template names with source and type, or inspect the raw YAML:

```sh
kvm-vm template list
kvm-vm template show ubuntu24-nat
sudo kvm-vm validate @ubuntu24-nat
sudo kvm-vm create --template ubuntu24-nat --dry-run
sudo kvm-vm clone nat01 @clone-target-nat --dry-run
```

`@NAME` and `--template NAME` are explicit alternatives to a definition path
for `validate`, `create` and `clone`. `.yaml` is optional. Local templates take
precedence over built-ins; invalid local files never fall back. See
[VM templates](templates.md) for installation, naming, paths and examples.

## validate

```bash
kvm-vm validate web01.yaml
kvm-vm validate --clone web02.yaml     # a clone target: no image needed
```

Reads the definition, applies defaults and [environment overrides](configuration.md#environment-overrides),
reads the SSH key files, and prints the effective definition. It does not contact
libvirt, so it cannot catch host problems such as a missing bridge or a
FORWARD policy that would drop bridged guest IPv4; use `create --dry-run`
for that. The firewall warning is described in
[Bridged guests and the host firewall](networking.md#bridged-guests-and-the-host-firewall).

## create

```bash
sudo kvm-vm create web01.yaml
sudo kvm-vm create web01.yaml --dry-run
sudo kvm-vm create web01.yaml --yes
```

1. Runs the same definition and SSH key validation as `validate`, then host
   pre-flight checks ([CPU compatibility](configuration.md#cpu-model), name,
   network, existing artifacts, credential destination,
   cached image size). Picks a MAC address when `mac: auto`. Prints the effective
   definition and asks `Create VM 'NAME'? [Y/n]`. Enter or `y`/`yes` continues;
   other answers cancel.
2. Downloads the image if it is not cached yet (`--refresh-image` downloads it
   again; see [Image cache](configuration.md#image-cache-and---refresh-image)).
3. Copies the image to a new disk, `/var/lib/libvirt/images/vm/NAME.qcow2`, and
   grows it to `disk_gib`.
4. Writes the cloud-init seed and defines the VM with `virt-install`.
5. Saves the effective definition and the state manifest.

`--yes` skips the interactive preview and confirmation, not validation or
pre-flight checks. Non-interactive execution requires `--yes` unless
`--dry-run` is used. Dry runs never prompt or create a VM. Cancelling returns
a nonzero exit status without downloading an image or creating VM artifacts.

The command returns when the VM has started. cloud-init then sets up the guest,
which takes a minute or more. To wait for it from the guest:

```bash
ssh admin@<vm-ip> sudo cloud-init status --wait
```

If `create` fails before the VM is defined, it removes only the files it created.
When the failure happens before any of those files exist, it says so and does
not claim that files were kept for recovery. Later failures keep everything
for inspection, and a retry refuses to overwrite the leftovers. If the VM no
longer exists in libvirt and only its kvm-vm state
and definition are left, `create` can reuse the name. Details are in
[Lifecycle operations around recovery state](lifecycle-recovery-safety.md#sequencing-and-interrupted-operations).

## list

```bash
sudo kvm-vm list              # all libvirt VMs, fast
sudo kvm-vm list --managed    # only VMs created by kvm-vm
sudo kvm-vm list --ips        # also look up addresses (slower)
```

Columns: name, state, managed by kvm-vm, autostart, vCPUs, memory and addresses.
See [Find a VM's address](networking.md#find-a-vms-address) for where `--ips`
gets its data.

## status

```bash
sudo kvm-vm status web01
```

Shows the libvirt domain information, the kvm-vm state manifest, the Snapshot
state, disks, network cards and known addresses. The Disks section shows each
disk/LUN's logical `Capacity` (binary units, from `virsh domblkinfo`), alongside
its target and source. Unavailable capacities and removable media show `-`;
this is not the actual allocated host storage or guest filesystem usage.

## monitor

```bash
sudo kvm-vm monitor web01                         # one sample after 1 second
sudo kvm-vm monitor                               # all domains on this host
sudo kvm-vm monitor --managed --interval 5 --count 0   # managed VMs, every 5s until Ctrl+C
sudo kvm-vm monitor web01 --interval 2 --count 10 --json  # 10 NDJSON samples
```

`monitor` compares successive libvirt `virsh domstats --raw` snapshots (each bracketed by UUID/name enumeration). It is **read-only**:
no agent or daemon is installed, and no VM, disk, or monitoring setting is
changed. A sample interval is required because CPU and I/O rates are derived
from differences between cumulative counters. `--count 0` runs continuously;
`--count 1` is the default. `--interval` accepts 0.1 through 3600 seconds.
Without a name, all libvirt domains are included; `--managed` excludes domains
without a kvm-vm state manifest. `--json` produces one JSON object per sample,
including `vm_id`, per-disk and per-interface counters, read/write operations per second and guest memory freshness, suitable for later collection.

The columns and JSON fields have specific meanings:

- `CPU`: percentage of the VM's allocated vCPU capacity (0–100% in typical
  operation). JSON also includes `cpu_host_percent`, where 100% is **one host
  CPU core**; a 4-vCPU VM can approach 400%. Values are sampled, not instantaneous.
- `GUEST RAM`: estimated guest non-reclaimable memory / currently allocated memory. Guest used is
  calculated as `balloon.available - balloon.usable` **only if** a recent
  balloon memory report exists. Without guest reports it shows `-` (unknown),
  not allocated RAM misrepresented as used RAM.
- `QEMU RSS`: resident physical memory of the host-side VM process. It is **not**
  the guest's actual memory usage, nor an exact measurement of VM ownership.
- `DISK SIZE`: sum of the logical capacities reported by libvirt for the VM's
  block devices (`disk_capacity_bytes` in JSON). If some devices do not report
  capacity, only known capacities are summed; if none report it, `-` is shown.
- `DISK PHYS`: libvirt's physical size of the disk source files, not guest
  filesystem occupancy or total host storage consumed (snapshot backing chains
  are not included).
- `DISK R/s`, `DISK W/s`, `NET RX/s`, `NET TX/s`: byte rates, aggregated across
  devices. Network direction is relative to the **guest**. Missing counters,
  shut-off guests and newly discovered devices appear as `-` / `null` rather
  than invented zeroes. Rate columns use binary byte units (`MiB`, etc.).

Guest memory used may be unavailable by default. It requires guest balloon
support with fresh statistics; an administrator may enable live polling with
`virsh dommemstat web01 --period 10 --live` (this alters domain configuration
at runtime and is **not** executed by `monitor`). The actual support depends
on the VM definition, guest drivers and libvirt. No guest-agent is required for
CPU, disk I/O or network counters. This command is for live sampling, not
historical storage, alerting, in-guest filesystem usage, or host-wide
monitoring.

## identity

```sh
sudo kvm-vm identity --json
```

Read the persisted monitoring Host UUID and all visible local libvirt Domain UUIDs, including inactive and unmanaged VMs. Host fields are null if remote identity is not saved. No UUID is generated; this is neither writer liveness nor ownership authorization. See [Identity CLI contract](integration/identity.md).

## exporter

```sh
sudo kvm-vm exporter --managed
curl http://127.0.0.1:9179/metrics
```

Serves Prometheus-compatible VM metrics and starts a read-only background sampler.
No extra Python dependencies or automatically installed service are needed.
See [Prometheus exporter](prometheus.md) for metrics, security, PromQL and systemd examples.

## console

```bash
sudo kvm-vm console web01
```

Attaches to the serial console. Press `Ctrl+]` to leave. Attaching does not
unlock any password; to log in on the console, see
[Console password login](access.md#console-password-login), or
[set the management user's password](access.md#set-the-management-users-password) offline.

## reinstall

Reinstall replaces the VM's system disk with a fresh copy of a cloud image.
**Everything stored on the system disk is lost.** Data disks you attached stay
attached and untouched.

```bash
sudo kvm-vm reinstall web01                     # same OS as before
sudo kvm-vm reinstall web01 --os debian13       # switch to another OS
sudo kvm-vm reinstall web01 --os rocky9 --force --yes   # in a script, VM running
```

Kept from the saved definition: vCPUs, memory, disk size, MAC address, IP
settings, cloud-init user and SSH keys, SSH port, console password setting, and
the network attachment (bridge, NAT network or Macvtap parent). Environment
overrides are ignored.

Changed: the guest gets new SSH host keys, so SSH clients will warn about a
changed key (remove the old one with `ssh-keygen -R <vm-ip>`). If console
password login is on, a new password is required and created; the old one stops
working.

| Option | Meaning |
|---|---|
| `--os <alias\|url\|path>` | A [built-in alias](configuration.md#built-in-aliases), an image URL or a local image path. |
| `--image-url <url>` | Use this image URL. |
| `--image-path <path>` | Use this local image. |
| `--os-variant <variant>` | Set the libosinfo variant for `virt-install`. |
| `--refresh-image` | Download the image again even if it is cached. |
| `--console-password-file <path>` | Required when console password login is on. The new password is written before the VM is shut down or the disk is replaced. |
| `--no-start`, `--dry-run`, `--yes`, `--force` | See [Before you start](#before-you-start). |

Use only one of `--os`, `--image-url` and `--image-path`.

`--dry-run` checks the definition, [CPU compatibility](configuration.md#cpu-model)
of the selected image, network, SSH keys and credential path. The
Snapshot, checkpoint and disk dependency checks run only in a real reinstall.

If a reinstall is interrupted, see
[Interrupted reinstall](lifecycle-recovery-safety.md#interrupted-reinstall).

## clone

Clone copies a shut-off VM's system disk to a new VM with its own identity.

```bash
sudo virsh shutdown web01
sudo virsh domstate web01            # wait for "shut off"
kvm-vm validate --clone web02.yaml
sudo kvm-vm clone web01 web02.yaml
```

The target definition looks like
[`examples/clone-target.yaml`](../examples/clone-target.yaml). It has no
`storage.image`: the source disk is the image. If `disk_gib` is left out, the
clone keeps the source disk size.

What happens:

```text
source system disk
      |
      +-- qemu-img convert --> new independent qcow2
                                  |
                                  +-- virt-sysprep, selected operations only:
                                  |     machine-id, ssh-hostkeys, net-hostname,
                                  |     net-hwaddr, dhcp-client-state,
                                  |     udev-persistent-net, lvm-system-devices,
                                  |     random-seed
                                  |
                                  +-- cloud-init clean
                                  |
                                  +-- new MAC address and cloud-init instance ID
                                  |
                                  +-- network, user and SSH settings from the target YAML
```

kvm-vm does not run `virt-sysprep`'s default operation set, so user accounts and
application data in the guest are kept. The source VM is not changed.

The clone keeps the source's OS variant, so `virt-install` gives it the same
virtual hardware defaults. To choose another variant, for example after an
in-place upgrade of the source guest, set `vm.os_variant` in the target
definition. See [os_variant](configuration.md#os_variant). `clone --dry-run`
shows the inherited value; `validate --clone` cannot, because it does not know
the source.

Limits:

- Linux guests only (a `virt-sysprep` limit).
- The source must be shut off.
- The source system disk must be a standalone qcow2 or raw file.
- Only the system disk is copied. Data disks are not.
- The target disk cannot be smaller than the source. A larger disk is allowed;
  the guest's cloud-init or tools must grow the partition and filesystem.
- VMs with a Snapshot, checkpoints, backing chains or running jobs are refused.

For console passwords on clones, see
[Clones and reinstalls](access.md#clones-and-reinstalls).

### Check virt-sysprep support

`kvm-vm clone ... --dry-run` runs `virt-sysprep --dry-run` on the source disk
with the operations above, so that is the quickest test. kvm-vm needs at least
`machine-id` and `ssh-hostkeys`; it skips other operations that the host's
`virt-sysprep` does not have.

To test an image that is not a VM yet:

```bash
virt-sysprep --list-operations         # what this host supports
virt-inspector -a /path/to/image.qcow2 # must report the OS and its mount points
virt-sysprep --dry-run -a /path/to/image.qcow2 \
  --operations machine-id,ssh-hostkeys,net-hostname,net-hwaddr,dhcp-client-state,udev-persistent-net,lvm-system-devices,random-seed
```

If the last command finishes without mount errors or "unknown OS" warnings,
clone will work with that image.

## delete

```bash
sudo kvm-vm delete web01                # asks you to type the name
sudo kvm-vm delete web01 --yes          # no prompt
sudo kvm-vm delete web01 --force --yes  # also power off a running VM
sudo kvm-vm delete web01 --keep-storage # undefine only, keep all files
```

For a VM created by kvm-vm, `delete` removes the libvirt domain and only the files
kvm-vm recorded: the system disk, the cloud-init files, the effective definition
and the state manifest. It never uses `virsh undefine --remove-all-storage`, so
data disks you attached later are never deleted. Console password files are not
deleted either; remove them yourself.

- A running VM is refused unless you add `--force`.
- `--keep-storage` removes only the libvirt domain. kvm-vm keeps the disk,
  cloud-init files, definition, state and NVRAM, so nothing is orphaned silently.
- For a VM that kvm-vm did not create, only `--keep-storage` is allowed.

## snapshot

A Snapshot is one short-lived rollback point per VM, taken before a risky change.
It lives on the same host and storage as the VM, so it is **not a Backup**.

```bash
sudo kvm-vm snapshot create web01                  # running or shut off; no reboot
sudo kvm-vm snapshot status web01                  # none, ready or needs attention
sudo kvm-vm snapshot delete web01 --yes            # keep the change, drop the Snapshot
sudo kvm-vm snapshot rollback web01 --yes --force  # undo the change and start again
```

For a running VM, `create` briefly freezes the guest filesystems through the QEMU
guest agent. `--no-quiesce` skips the freeze and gives a crash-consistent
Snapshot. Rollback returns the disk, the VM configuration and the kvm-vm files to
the Snapshot and keeps the VM's identity.

Snapshots and incremental Backups are never combined. Read
[Snapshots](snapshots.md) before first use: it covers the tested hosts, what is
checked, failures, AppArmor hosts, and the order of steps with Backups.

## backup check

kvm-vm does not make Backups itself. The
[Backup and Restore procedure](full-backup-restore.md) uses `virtnbdbackup` and
`virtnbdrestore` directly. It passed one cross-host exercise (Debian 13 to
AlmaLinux 9.8, one guest), for a full Backup and for chosen points of a full plus
incremental history; other guests, applications and host combinations are
untested. Before any Restore, check the Backup directory:

```bash
kvm-vm backup check /backups/web01
kvm-vm backup check /backups/web01 --until virtnbdbackup.2
```

`virtnbdrestore` can exit successfully while restoring an incomplete or
out-of-order history. `backup check` reads the directory only, refuses such a
history, and prints the checkpoints a Restore would apply. See
[ADR 0004](adr/0004-pre-restore-backup-check.md).

## When a command refuses to run

`clone`, `reinstall` and `delete` work on VMs with a standalone qcow2 or raw
system disk and, optionally, file or block data disks. They refuse a VM that has:

- a kvm-vm Snapshot or an unfinished Snapshot operation (delete it first with
  `kvm-vm snapshot delete`, which keeps the current data);
- libvirt checkpoints, other snapshots or backing chains;
- disk paths that do not agree between libvirt and kvm-vm;
- running block or backup jobs.

A refusal changes nothing. The error message names what to check. The full rules
are in [Lifecycle operations around recovery state](lifecycle-recovery-safety.md).
