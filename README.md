English | [繁體中文](README.zh-TW.md)

# kvm-vm

A lightweight declarative VM manager for KVM/libvirt.

Manage the VM lifecycle on a single host using YAML definitions, without
requiring an additional management daemon or a centralized control plane.
`kvm-vm` uses standard tools (`virt-install`, `virsh`, `qemu-img`, cloud-init)
and keeps two records for every VM it creates: the effective definition and a
state manifest. Later commands such as `reinstall`, `clone` and `delete` use
these records, so they never have to guess how a VM was built.

It replaces hand-written `virt-install` command lines, not OpenStack or Proxmox.
See [What kvm-vm does not do](#what-kvm-vm-does-not-do).

- [Quick start](#quick-start)
- [Everyday commands](#everyday-commands)
- [Documentation](#documentation)
- [Upgrade and migration](docs/upgrade.md)
- [Safety rules](#safety-rules)
- [Requirements](#requirements)
- [What kvm-vm does not do](#what-kvm-vm-does-not-do)

**One-command Prometheus + Grafana monitoring:** `sudo ./tools/setup-monitoring.sh` (requires Docker Engine + Compose v2). See [Docker local VM monitoring](docs/monitoring-stack.md).

## Quick start

These steps create a first VM on libvirt's `default` NAT network, which needs no
changes to the host's network. Run them on the KVM host.

**1. Install the host packages.**

Debian / Ubuntu:

```bash
sudo apt install qemu-system-x86 qemu-utils libvirt-daemon-system libvirt-clients \
  virt-install cloud-image-utils python3 python3-yaml \
  guestfs-tools libosinfo-bin iproute2 openssh-client openssl
```

RHEL / Rocky Linux / AlmaLinux 9 or later:

```bash
sudo dnf install qemu-kvm qemu-img libvirt virt-install xorriso python3 python3-pyyaml \
  guestfs-tools libosinfo iproute openssh-clients openssl
for drv in qemu network nodedev nwfilter secret storage interface; do
  sudo systemctl start virt${drv}d{,-ro,-admin}.socket
done
```

RHEL 9 and later use libvirt's modular daemons (`virtqemud` and others), which
are enabled when the packages are installed. The loop, from Red Hat's
documentation, starts them without a reboot. Do not also enable `libvirtd`: it
conflicts with the modular daemons.

For older releases, see [Requirements](#requirements).

**2. Install kvm-vm** from a checkout of this repository:

```bash
sudo ./install.sh
```

This installs `/usr/local/sbin/kvm-vm`, the companion tools `kvm-vm-bridge`,
`kvm-vm-check`, `kvm-vm-forward`, `kvm-vm-nat-ip` and `kvm-vm-ip`, built-in VM templates and their directories. Run it again
to upgrade. The installer uses POSIX `sh` (no Bash required);
`sudo sh ./install.sh` also works. The other setup scripts may still require Bash.

**3. Make sure you have an SSH key.** The examples use `~/.ssh/id_ed25519.pub`.
If it does not exist, create it with `ssh-keygen -t ed25519`.

**4. Make sure the NAT network is running.**

```bash
sudo virsh net-list --all
```

If `default` is not `active`, start it and turn on autostart:

```bash
sudo virsh net-start default
sudo virsh net-autostart default
```

**5. Create the VM from an installed template.** `debian13-nat` ([source YAML](examples/debian13-nat.yaml))
describes `debian13-nat01`, a Debian 13 VM with 2 vCPUs, 4 GiB of memory and a 40 GiB
disk.

```bash
kvm-vm template list
kvm-vm template show debian13-nat
sudo kvm-vm validate @debian13-nat          # check the file, show all values
sudo kvm-vm create @debian13-nat --dry-run  # also check the host
sudo kvm-vm create @debian13-nat
```

`create` automatically validates the definition and runs host pre-flight checks,
then displays the effective definition and asks for confirmation (Enter = yes).
For automation, use `create --yes`; `--dry-run` never prompts.

To change some values without editing the YAML, set
[environment overrides](docs/configuration.md#environment-overrides). This
previews a second VM, `debian13-nat02`, from the same template with more
resources (drop `--dry-run` to create it):

```bash
sudo KVM_VM_NAME=debian13-nat02 KVM_VM_VCPUS=4 KVM_VM_MEMORY=8192 KVM_VM_DISK=80 \
  kvm-vm create @debian13-nat --dry-run
```

The first run downloads the Debian cloud image, which can take a few minutes.

For AlmaLinux 10 on a host limited to x86-64-v2, preview
`sudo kvm-vm create @almalinux10-v2-nat --dry-run`. The standard
`@almalinux10-nat` requires v3. See [host defaults](docs/configuration.md#host-configuration-file).

**6. Connect.** cloud-init sets up the guest after it starts, which takes a
minute or two.

```bash
sudo kvm-vm list --ips    # find the address
ssh admin@<vm-ip>         # admin is cloud_init.user
```

To remove the test VM: `sudo kvm-vm delete debian13-nat01 --force --yes`.

**Next steps:** choose or customize [VM templates](docs/templates.md), or write your own definition with the
[VM definition reference](docs/configuration.md), and put VMs on your LAN with
bridge or Macvtap mode ([Networking](docs/networking.md)).

## Everyday commands

Run these as root, for example with `sudo`. `kvm-vm COMMAND --help` lists every
option, and the [command reference](docs/commands.md) explains them.

| Task | Command |
|---|---|
| Check a definition (offline) | `kvm-vm validate vm.yaml` |
| Preview a create on this host | `kvm-vm create vm.yaml --dry-run` |
| List / inspect templates | `kvm-vm template list` / `kvm-vm template show NAME` |
| Create from a template | `kvm-vm create @debian13-nat` |
| Create from a YAML file | `kvm-vm create vm.yaml` |
| List VMs with their addresses | `kvm-vm list --ips` |
| Show one VM in detail | `kvm-vm status web01` |
| Sample VM CPU, memory and I/O | `kvm-vm monitor web01` |
| Discover monitoring Host UUID and VM UUIDs | `kvm-vm identity --json` |
| Prometheus VM metrics | `kvm-vm exporter --managed` |
| Open the serial console (leave with `Ctrl+]`) | `kvm-vm console web01` |
| Reset the management password online (QGA) | `kvm-vm reset-password web01 --password-file /root/credentials/new.json` |
| Reinstall the OS, keeping the settings | `kvm-vm reinstall web01 [--os debian13]` |
| Clone a shut-off VM | `kvm-vm clone web01 web02.yaml` |
| Delete a VM and the files kvm-vm made | `kvm-vm delete web01` |
| Remove a VM from libvirt but keep its files | `kvm-vm delete web01 --keep-storage` |
| Take a rollback point before a change | `kvm-vm snapshot create web01` |
| Keep the change | `kvm-vm snapshot delete web01 --yes` |
| Undo the change | `kvm-vm snapshot rollback web01 --yes --force` |
| Check a Backup before a Restore | `kvm-vm backup check /backups/web01` |

For Prometheus (metrics endpoint, service configuration, PromQL and security), see [Prometheus exporter](docs/prometheus.md).

Common options: `--dry-run` checks without changing anything, `--yes` skips the
prompt (for scripts), `--force` powers off a running VM first, and `--no-start`
leaves the VM shut off.

## Monitoring

Start with the [monitoring architecture and guide](docs/monitoring.md): Local history on one host, Agent outbound central collection across NAT, or Hybrid local + central history. Includes Host/VM UUIDs, expected-host inventory, managed writer credentials, alerting, independent observation and external Panel integration.

| Use case | Guide |
|---|---|
| One KVM host | [Local monitoring](docs/monitoring-stack.md) |
| Multi-site monitoring | [Central deployment and operations](docs/central-monitoring.md) |
| Existing multi-user VM Panel | [Panel integration](docs/integration/monitoring-api.md) |
| Test and release gates | [Monitoring acceptance](docs/monitoring-acceptance.md) |

Central Grafana and TSDB stay operator-only (`customer-readiness` BLOCKED). A trusted private Panel service can integrate, but its customer feature requires separate live acceptance.

For running managed VMs, use `sudo kvm-vm maintenance apply web01 --profile balanced --yes` and `kvm-vm maintenance status web01` without reinstalling. See [Guest maintenance](docs/maintenance.md).

## Documentation

| I want to... | Read |
|---|---|
| Use or customize VM templates | [VM templates](docs/templates.md) |
| Write a VM definition: fields, defaults, images, overrides | [VM definition reference](docs/configuration.md) |
| Stagger and optionally deprioritize guest maintenance jobs | [Guest maintenance](docs/maintenance.md) |
| Choose between bridge, NAT and Macvtap | [Networking](docs/networking.md) |
| Create the host bridge that bridge mode needs | [Host bridge setup](docs/bridge-host.md) |
| Forward host ports to a NAT VM via libvirt hooks | [NAT VM port forwarding (kvm-vm-forward)](docs/forward-nat.md) |
| Switch a NAT VM between dynamic DHCP and a fixed IP | [NAT VM dynamic / fixed IP switching (kvm-vm-nat-ip)](docs/nat-ip.md) |
| Change Bridge/Macvtap guest IPv4/IPv6 and saved configuration | [Guest IP maintenance (kvm-vm-ip)](docs/guest-ip.md) |
| Audit the host, detect configuration drift and diagnose VM-to-SSD TRIM | [Host audit, drift and TRIM diagnostics (kvm-vm-check)](docs/kvm-vm-check.md) |
| Look up what a command does | [Command reference](docs/commands.md) |
| Configure Prometheus metrics | [Prometheus exporter](docs/prometheus.md) |
| Log in on the console, or regain access | [Access and security](docs/access.md) |
| Use Snapshots safely | [Snapshots](docs/snapshots.md) |
| Back up a VM and restore it on another host | [Backup and Restore](docs/full-backup-restore.md) |
| Understand why clone, reinstall or delete refused | [Lifecycle operations around recovery state](docs/lifecycle-recovery-safety.md) |
| Run the tests | [Testing](tests/README.md) |
| Look up a term such as Snapshot or Backup | [Glossary](GLOSSARY.md) |
| Read why it is designed this way | [Architecture decisions](docs/adr/) |

Pending Guest IP changes now require explicit recovery (`kvm-vm-ip recover NAME --resume` or `--rollback`) before managed lifecycle/IP/NAT/Forward writes can continue. See the [Guest IP recovery runbook](docs/guest-ip.md#failure-handling). Version 3 enables native management. The [real-host acceptance report](tests/evidence/v3-final/README.md) lists the results and open release gates.

## Safety rules

- **`delete` removes only what kvm-vm created**: the system disk, the cloud-init
  files, the definition and the state. Data disks you attached are never deleted.
- **`reinstall` erases the system disk.** The settings and data disks are kept.
- **`clone` works only on a shut-off VM** and copies only its system disk.
- **Destructive commands ask first.** `delete` and `reinstall` ask you to type
  the VM name unless you pass `--yes`, and refuse a running VM unless you pass
  `--force`.
- **A Snapshot is not a Backup.** It is one short-lived rollback point on the same
  storage. Use the [Backup procedure](docs/full-backup-restore.md) to survive the
  loss of the host.
- **Passwords are locked and SSH is key-only.** Console password login is opt-in.
- **With Macvtap, the host cannot reach its own VM over the network.** Use another
  machine or the console.

## Requirements

- A Linux host with KVM (`/dev/kvm`) and libvirt, used through `qemu:///system`.
  kvm-vm is tested on Debian 13 and AlmaLinux 9.8 hosts.
- Python 3.8 or later with PyYAML. libvirt's Python bindings are not needed:
  kvm-vm runs `virsh`, `virt-install` and `qemu-img`.
- A tool to build the cloud-init seed image: `cloud-localds`, `genisoimage`,
  `mkisofs`, `xorrisofs` or `xorriso`. kvm-vm uses the first one it finds.
- For `clone`: `virt-sysprep` and `virt-customize` (package `guestfs-tools`).
- For Macvtap: `ip` (package `iproute2` or `iproute`).
- For console password login: `openssl`.
- Recommended: `osinfo-query` (package `libosinfo-bin` or `libosinfo`). Without
  it, every VM uses the `generic` OS variant.

Older releases:

- Debian 11 and older: install `virtinst` instead of `virt-install`, and
  `libguestfs-tools` instead of `guestfs-tools`.
- RHEL 8 family: the default `python3` is 3.6, which is too old for kvm-vm, and
  these hosts are not tested. The package names also differ: `genisoimage`
  instead of `xorriso`, and `libguestfs-tools` instead of `guestfs-tools`.

## What kvm-vm does not do

kvm-vm manages VMs on one host. It does not:

- live-migrate VMs, or manage clusters or shared storage such as Ceph/RBD;
- keep more than one Snapshot per VM, or make Backups itself (it only checks them
  before a Restore);
- add more than one network card, set VLAN tags, or manage data disks (you can
  attach data disks yourself, and kvm-vm leaves them alone);
- prepare Windows guests;
- change an existing VM to match an edited definition (no drift correction);
- create or change host bridges, firewall rules, libvirt networks/hooks or
  physical NICs. The optional [kvm-vm-bridge](docs/bridge-host.md) tool can
  create one bridge when you run it, the optional
  [kvm-vm-forward](docs/forward-nat.md) tool can manage NAT port forwarding
  through libvirt hooks, and the optional [kvm-vm-nat-ip](docs/nat-ip.md) tool
  can manage NAT DHCP fixed-IP reservations.

## Development

```bash
python3 -m pytest tests -q   # offline tests; real-VM tests skip unless run as root on a KVM host
bash tests/smoke.sh
```

See [Testing](tests/README.md) for the real-host tests.

## License

GPL-3.0. See [LICENSE](LICENSE).

### v3.1.0

You can now set host defaults in `/etc/kvm-vm/config.env` and use stable symlinks for VM disk directories. The `create` and `reinstall` commands check image CPU requirements and support AlmaLinux 10 on x86-64-v2 hosts.

### v3.0.0

New VMs use native management records. Existing VMs keep their legacy records until explicit migration activation. Install the matching companion tools and verify a restorable backup before activation. See the [upgrade and downgrade runbook](docs/upgrade.md).
