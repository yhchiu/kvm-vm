---
status: in_progress
date: 2026-11-29
---

# Optional kvm-vm-nat-ip companion tool for NAT fixed/dynamic IP switching

Add a standalone companion CLI `tools/kvm-vm-nat-ip` that toggles libvirt NAT
VMs between dynamic DHCP and fixed (DHCP-reserved) IPv4 addresses without
editing guest OS network files, editing `/etc/kvm-vm/definitions/*.yaml`, or
restarting libvirt networks or VMs.

## Architecture decisions

- `kvm-vm` itself remains unchanged (still does not modify libvirt networks or
  perform drift correction on existing VMs).
- `kvm-vm-nat-ip` wraps `virsh net-update <net> add|modify|delete ip-dhcp-host
  --live --config`, which updates both the live `dnsmasq` instance and the
  persistent libvirt network XML without restarting the network.
- Supports `--from-lease` to pin a running VM's current dynamic DHCP lease IP
  in place (zero IP change, zero disconnect, zero reboot). `dnsmasq` natively
  withholds static `<host>` reservations even when the IP lies inside `<range>`.
- Cross-checks `/etc/kvm-vm/forwards/<vm>.yaml` (read-only) to prevent
  accidentally unpinning or changing the IP of a VM with active port-forwarding
  rules (overrideable with `--force`).
- Cross-checks `/etc/kvm-vm/definitions/<vm>.yaml` (read-only) to catch
  conflicts with guest-side `ipv4.method: static` or `disabled`.
- Supports cleaning up orphaned DHCP reservations when the VM domain has
  already been deleted from libvirt.
- Never starts, stops, or reboots VMs automatically; prints clear notices when
  guest DHCP renewal or manual reboot is needed.
- Uses an `fcntl.flock` lock at `/var/lib/kvm-vm/state/.nat-ip-lock` to
  serialize concurrent updates.

## Test strategy

- **Unit tests** (`tests/test_nat_ip_tool.py`): IPv4/MAC/name validation,
  `<host>` XML construction and parsing, dual-stack `<ip>` parent-index
  selection, subnet/gateway/broadcast/collision validation.
- **Offline stateful integration tests** (`tests/test_nat_ip_tool.py`): mock
  `virsh` applying real `net-update add|modify|delete --live --config` XML
  mutations across `pin --from-lease`, `pin --ip`, idempotent re-pin, modify
  reservation, `unpin`, orphan reservation cleanup, `list` (`--all-networks`,
  `--json`), `show`, `check` (drift & forward mismatch detection), `--dry-run`,
  and cross-tool `kvm-vm-forward` protection + `--force` overrides.
- **Installer and smoke tests** (`tests/test_install_sh.py`, `tests/smoke.sh`,
  `tests/test_unit.py`): verify POSIX installation, executable bit, compile,
  and `--help`/`--version`.
- **Real-host E2E**: manual acceptance steps documented in `docs/nat-ip.md`.

## Planned commits

1. `docs(plan): add design spec for kvm-vm-nat-ip companion tool`
2. `feat(tools): add kvm-vm-nat-ip to toggle NAT VM fixed and dynamic IPs`
3. `test(nat-ip): add unit and stateful virsh integration tests for kvm-vm-nat-ip`
4. `chore(install): install kvm-vm-nat-ip and update installer and smoke checks`
5. `docs(networking): document kvm-vm-nat-ip and cross-link NAT IP guides`
