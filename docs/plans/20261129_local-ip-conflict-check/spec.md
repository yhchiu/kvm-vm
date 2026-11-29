---
status: in_progress
date: 2026-11-29
---

# Local-host static IP conflict checks for create, clone, reinstall, and restore

Add local-host duplicate static IP guardrails before `kvm-vm create`, `clone`,
and `reinstall` (including `--dry-run`) as well as destination-host conflict
checks in `tests/restore_recovery_point.py`, with a safe escape hatch
(`--allow-ip-conflict`) for pre-staging replacement VMs with `--no-start`.

## Scope and boundaries

- **Local host only**: no active LAN ARP/ICMP probes, no new package
  dependencies, and `kvm-vm validate` remains strictly offline.
- **Attachment-scoped matching**: conflicts between VMs are matched on the same
  network attachment (`("bridge", bridge)`, `("macvtap", parent)`, or
  `("nat", libvirt_network)`) so isolated networks on the same host do not
  trigger false positives. Host interface IPs are checked host-wide (excluding
  loopback and link-local) because Linux routes all local host IPs in
  `RT_TABLE_LOCAL`.
- **Local sources inspected for static IPs**:
  1. Offline static IPv4 sanity checks in `normalize_definition` (`ip != gateway`,
     non-loopback/unspecified/multicast, non-network/broadcast for prefix < 31).
  2. KVM host interfaces (`ip -j addr show`).
  3. Managed VM effective definitions in `DEF_DIR/*.yaml` for existing libvirt
     domains (covers shut-off VMs such as `clone` sources, `--no-start` VMs,
     and QGA-less Macvtap VMs; ignores stale definitions whose domain no longer
     exists).
  4. Libvirt NAT `<dhcp><host>` reservations when `mode == "nat"`.
  5. Live IPs of running VMs attached to the same network (`virsh domifaddr`
     with a short bounded timeout so an unresponsive QGA never stalls preflight).
- **Escape hatch (`--allow-ip-conflict`)**:
  - Must be combined with `--no-start` (or `vm.start: false` in the definition);
    otherwise refused so a duplicate-IP VM cannot boot immediately.
  - Downgrades detected local IP conflicts to explicit warnings.
- **Restore**: `kvm-vm backup check` stays offline per ADR 0004. Destination
  UUID, MAC, and local static IP conflict checks are added to
  `tests/restore_recovery_point.py` and documented in
  `docs/full-backup-restore.md`.

## Test strategy

- Unit and mocked CLI tests (`tests/test_ip_conflict.py`): offline IPv4 sanity
  checks, all local conflict sources (managed shut-off/running definitions,
  clone source VM, Macvtap same-parent, host interface IP, unmanaged running
  VM with QGA timeout handling, NAT DHCP reservation), non-conflict isolation
  cases (different bridge/parent, stale deleted YAML, reinstall self-skip,
  DHCP VMs), and `--allow-ip-conflict` enforcement with/without `--no-start`.
- Restore preflight unit tests (`tests/test_restore_recovery_point.py`): UUID,
  MAC, and local static IP conflict checks.

## Planned commits

1. `docs(plan): add spec for local static IP conflict checks`
2. `feat(vm): check local static IP conflicts on create, clone, and reinstall`
3. `test(vm): add tests for local static IP conflict checks and --allow-ip-conflict`
4. `feat(restore): check destination UUID, MAC, and local static IP before restore`
5. `docs(networking): document local static IP conflict checks and --allow-ip-conflict`
