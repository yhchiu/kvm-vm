English | [繁體中文](nat-ip.zh-TW.md)

# NAT VM dynamic / fixed IP switching (kvm-vm-nat-ip)

`kvm-vm-nat-ip` is an optional standalone companion tool for toggling libvirt
NAT VMs between **dynamic DHCP** and **fixed IPv4** addresses without manually
editing libvirt network XML, `/etc/kvm-vm/definitions/*.yaml`, or guest OS
network configuration files.

It wraps libvirt's native `virsh net-update <net> add|modify|delete
ip-dhcp-host ... --live --config`, updating both the live `dnsmasq` instance
and the persistent network XML without restarting the virtual network. It
**never starts, stops, or reboots VMs automatically**.

- [Scope and design boundary](#scope-and-design-boundary)
- [Installation](#installation)
- [Commands](#commands)
- [Safety coordination with kvm-vm-forward](#safety-coordination-with-kvm-vm-forward)
- [Limitations and drawbacks](#limitations-and-drawbacks)
- [Testing](#testing)

## Scope and design boundary

- **Libvirt NAT networks only** (such as `default` / `virbr0`): the guest keeps
  using DHCP while libvirt's `dnsmasq` always assigns the same IP to its MAC.
- **Zero-downtime in-place pinning (`--from-lease`)**: `dnsmasq` supports
  static `<host>` entries inside the dynamic `<range>` and automatically
  withholds reserved addresses from other guests. Running
  `pin <vm> --from-lease` locks a running VM's current dynamic lease in place
  with **no IP change, no SSH disconnect, and no reboot**.
- **Guest-OS agnostic**: does not require QEMU Guest Agent and works regardless
  of whether the guest uses netplan, ifupdown, systemd-networkd,
  NetworkManager, or a non-Linux OS.
- **Survives `kvm-vm reinstall`**: `reinstall` preserves the VM's MAC address,
  so the rebuilt guest receives the same fixed IP automatically.
- **Not for Bridge or Macvtap**: those modes rely on your LAN router's DHCP.
  Configure `network.ipv4.method: static` (or `KVM_VM_IPV4`) when creating the
  VM, or add a reservation on your LAN DHCP server.

## Installation

`sudo ./install.sh` installs `/usr/local/sbin/kvm-vm-nat-ip` (overridable via
`NAT_IP_DEST`). To install only this tool:

```bash
sudo install -Dm0755 tools/kvm-vm-nat-ip /usr/local/sbin/kvm-vm-nat-ip
```

Requirements: Linux KVM host, Python 3.8+, PyYAML, and `virsh`. Mutating
commands (`pin`, `unpin`) require root.

## Commands

```text
kvm-vm-nat-ip pin <vm> (--ip <ipv4> | --from-lease) [--network <net>] [--dry-run] [--force]
kvm-vm-nat-ip unpin <vm> [--network <net>] [--yes] [--dry-run] [--force]
kvm-vm-nat-ip list [--network <net> | --all-networks] [--json]
kvm-vm-nat-ip show <vm> [--network <net>] [--json]
kvm-vm-nat-ip check [<vm>] [--network <net>] [--json]
```

### Pin a dynamic NAT VM to a fixed IP (`pin`)

```bash
# Option 1 (recommended, zero disruption): lock the VM's current live DHCP lease
sudo kvm-vm-nat-ip pin web01 --from-lease --dry-run
sudo kvm-vm-nat-ip pin web01 --from-lease

# Option 2: assign an explicit IPv4 (automatically modifies an existing reservation)
sudo kvm-vm-nat-ip pin web01 --ip 192.168.122.50
```

Before updating libvirt, `pin` verifies that the NAT network is active with an
IPv4 `<dhcp>` block, the IP lies inside the NAT subnet (and is not the gateway,
network, or broadcast address), does not collide with another MAC's reservation
or live lease, does not collide with another VM's `guest_ip` in
`/etc/kvm-vm/forwards/`, and does not conflict with a guest-side static IP in
`/etc/kvm-vm/definitions/<vm>.yaml`.

If a running VM is changed to a **different** IP than its current lease, the
tool does not reboot it; it prints a notice to renew DHCP inside the guest or
reboot manually.

### Switch a fixed NAT VM back to dynamic DHCP (`unpin`)

```bash
# Preview the reservation removal
sudo kvm-vm-nat-ip unpin web01 --dry-run

# Remove the reservation (returns VM to dynamic DHCP)
sudo kvm-vm-nat-ip unpin web01 --yes
```

- If a VM was already deleted via `kvm-vm delete` leaving an orphaned `<host>`
  entry in the libvirt network XML, `unpin <vm> --yes` can remove that orphan
  reservation as well.
- Running VMs are never rebooted; their current lease persists until expiry,
  guest DHCP renewal, or manual reboot.

### Inspect and check (`list` / `show` / `check`)

```bash
# List all VMs on 'default' with their IP mode (pinned / static / dynamic / orphan) and live leases
sudo kvm-vm-nat-ip list
sudo kvm-vm-nat-ip list --all-networks --json

# Show detailed NAT IP status for one VM
sudo kvm-vm-nat-ip show web01

# Audit NAT DHCP reservations, orphan entries, lease drift, and kvm-vm-forward consistency
sudo kvm-vm-nat-ip check
sudo kvm-vm-nat-ip check web01
```

## Safety coordination with kvm-vm-forward

`kvm-vm-nat-ip` inspects `/etc/kvm-vm/forwards/*.yaml` read-only (see
[NAT VM port forwarding](forward-nat.md)):

- When a VM has **enabled** port-forwarding rules, `unpin` and changing the
  pinned IP to a different address are **refused by default** so forwarding
  does not silently break or target another guest. Disable/delete forwarding
  first, or pass `--force` and update `kvm-vm-forward` afterward.
- Once a VM is pinned with `kvm-vm-nat-ip pin`, `kvm-vm-forward` immediately
  recognizes its DHCP reservation as a valid fixed IP.

## Limitations and drawbacks

1. **Libvirt NAT IPv4 only**: does not manage IPv6, Bridge, or Macvtap VMs.
2. **Stored in host libvirt network XML**: reservations live on the host's
   libvirt network, not inside `/etc/kvm-vm/definitions/<vm>.yaml`. Restoring a
   VM backup on another host requires re-pinning it there.
3. **Changing to a new IP does not immediately renumber a running guest**:
   `dnsmasq` updates immediately, but the running guest keeps its old lease
   until DHCP renewal or a manual reboot (`--from-lease` avoids this).
4. **Orphaned reservations are not removed by `kvm-vm delete`**: `kvm-vm` does
   not edit libvirt networks. Run `kvm-vm-nat-ip list` or `check` to find
   `orphan` entries and remove them with `unpin <vm> --yes`.
5. **Guest-side static configuration takes precedence**: if the guest OS itself
   is configured with `ipv4.method: static` and never requests DHCP, a libvirt
   DHCP reservation has no effect.
6. **Stopping the libvirt network drops a running guest's bridge port.**
   `pin` stores the reservation with `--live` and `--config`, so the host
   entry is still in the network XML after that network is started again.
   The tool does not restart the network or the guest. Start the guest again
   to receive the reserved address.
7. **Unpin does not keep the old address out of the dynamic pool.** The
   reserved address is often inside the DHCP range. After the host entry is
   gone, a later DHCP request may receive that same address.

## Testing

Offline unit and stateful mock-`virsh` integration tests (make no host
changes):

```bash
python3 -m pytest tests/test_nat_ip_tool.py -v
```

For manual verification on a test KVM host:

1. Create a `default` NAT + DHCP VM and let it acquire a dynamic lease.
2. Run `sudo kvm-vm-nat-ip list` and confirm it shows `dynamic` with its live
   lease.
3. Run `sudo kvm-vm-nat-ip pin <vm> --from-lease` and verify SSH stays up,
   `virsh net-dumpxml default` contains the `<host>` entry, and
   `kvm-vm-forward check <vm>` passes.
4. Test `sudo kvm-vm-nat-ip unpin <vm> --yes` (and verify that an enabled
   `kvm-vm-forward` config blocks accidental unpinning).

Phase 9 checked a disposable DHCP guest on a separate NAT network, not the
host's default network. The gateway and an address outside the subnet were
refused. A dry-run did not change the XML. Pinning the current lease kept
SSH. Moving the reservation did not renumber the guest until it renewed
DHCP. The reservation survived a stop and start of that network. Unpin
removed the host entry. The tool still does not manage IPv6 reservations.
