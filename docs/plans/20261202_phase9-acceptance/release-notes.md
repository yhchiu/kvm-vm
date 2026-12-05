# Phase 9 release notes — v3.0.0 is not released

This is the Phase 9 record. For the subsequent recovery branch and cutover decision, see the [Phase 9.4 acceptance report](../../../tests/evidence/v3-final/README.md).

The production branch remains `feat/libvirt-native-management`.
`NATIVE_CUTOVER_ENABLED` is false. `VERSION` is still `2.1.0`.
The only tags are `v2.0.0` and `v2.1.0`. Do not install a lab tree that
sets the gate true over `/usr/local`.

## What changed since `0d75bc6`

These commits are on the production branch. The lab branch has the same
changes plus the gate set to true.

- Legacy reinstall keeps state v1 when the gate is on. Create and clone
  still follow the gate.
- Delete, snapshot, restore, image cache, and bridge setup refuse paths
  and names that are not owned by the VM being changed.
- Disk and NIC settings passed to virt-install are allow-listed, so a
  comma in a YAML value cannot replace the prepared disk.
- Port forwarding matches DNATed flows with a second `--ctstate DNAT`
  rule. iptables 1.8.9 does not accept `--ctstatus DNAT`. A failed apply
  removes the partial rules and a config created by that command.
- The acceptance restore script recognizes a native backup set before it
  looks for the legacy `config.json`.
- `kvm-vm-check` no longer treats libvirt's runtime disk `index` as a
  difference between the live domain and its saved configuration. A
  changed disk path is still reported.

## What a native VM changes

After `migrate activate`, or after create and clone with the gate on,
libvirt is the hardware record. `/etc/kvm-vm/provisioning/NAME.yaml`
holds image and guest policy only. `/var/lib/kvm-vm/state/NAME.json`
version 2 holds the UUID, owned paths, primary NIC binding, instance ID,
and provenance. There is no second database and no automatic migration
in `install.sh`.

An unmigrated VM stays on its effective YAML and state v1.

## Upgrade and downgrade

Upgrading the programs from v2.1.0 copies executables and built-in
templates. It does not rewrite provisioning, state, definitions, or
disks, and it does not migrate VMs.

Software downgrade does not undo a completed migration. A state v2 VM
cannot be made safe by copying its provisioning file and state file onto
a v2.1.0 tree. Migration rollback means restoring the legacy definition
and state v1 archived before `migrate activate`.

## Known limits

- Snapshots refuse to start when libvirt is older than 9.9. That check
  happens before any disk change. On this lab host, create, rollback, and
  delete passed only after libvirt 11.3.0 was installed. QEMU remained 7.2.22.
  A snapshot taken while the VM was shut off could not be deleted after the
  next boot until the VM was shut off again. The guest data was kept. A full
  backup started while another snapshot existed, and the following live
  delete also needed a shutdown. The guest files written after that snapshot
  were kept.
- `kvm-vm backup check` requires virtnbdbackup checksum files. Debian 12's
  1.9.15 package does not write them. 2.55 does.
- Native drift reports seed ISO contents as `UNKNOWN`.
- Macvtap still cannot be reached from the host that owns the parent NIC.
  Runtime traffic was not verified in this acceptance.
- A guest IP change is not atomic. SIGINT during the guest apply can leave
  the guest on the new address while provisioning and the canonical seed
  stay on the old address. The tool keeps the staging directory and releases
  the lifecycle lock.
- Forward rules were not checked across a host reboot. Restarting libvirtd
  does not answer that question.
- When NetworkManager takes over a NIC, the link-local address can remain
  while its interface identifier changes. The verified-address line lists
  only addresses that are no longer tentative.
- Same-host native restore will not overwrite an existing disk, seed,
  provisioning file, state file, or migration stage.
- A sealed copy that loses file timestamps is refused before any disk is
  written. The same set, copied with timestamps kept, restored on a
  second libvirt in a nested KVM host. The restored VM stayed shut off
  with autostart disabled until it was started on that host's own NAT.
- The legacy acceptance restore defines a domain again without its watchdog
  only when the destination reports an unknown watchdog model. Libvirt 11
  can add an itco watchdog that libvirt 9 refuses. Other define errors are
  not rewritten. Product native restore still defines the captured XML
  unchanged.
- The legacy acceptance restore creates disk and cloud directories mode
  0755. A 0700 directory left by umask 077 cannot be traversed by the QEMU
  user. A clean nested host then booted the restored guest. A later clean
  host restored another legacy full set, shut that guest off, and migrated
  it to native management. State became version 2, the UUID and MAC stayed
  the same, and guest identity still matched after the next boot. The nested
  host was then deleted.

## Why this is not v3.0.0

This acceptance session is closed without a release. Snapshot create,
rollback, and delete passed on the lab host after libvirt 11.3.0 was
installed. QEMU stayed 7.2.22. Macvtap traffic was skipped and is not
verified: the only unused physical port has no carrier, a macvlan on that
port does not deliver frames, and the management NIC was not used. Host
reboot checks were not run. An interrupted guest IP change is not atomic.
The production gate stays off. See
[the acceptance report](acceptance-report.md).
