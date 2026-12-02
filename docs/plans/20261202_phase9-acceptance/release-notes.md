# Release notes — v3.0.0 is not released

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
  happens before any disk change.
- `kvm-vm backup check` requires virtnbdbackup checksum files. Debian 12's
  1.9.15 package does not write them. 2.55 does.
- Native drift reports seed ISO contents as `UNKNOWN`.
- Macvtap still cannot be reached from the host that owns the parent NIC.
- Same-host native restore will not overwrite an existing disk, seed,
  provisioning file, state file, or migration stage.

## Why this is not v3.0.0

The lab host used for Phase 9 runs libvirt 9.0.0, so snapshot create,
rollback, and delete were not executed there. Macvtap traffic was not
verified: the only unused physical port has no carrier, and the
management NIC was not used. Those gaps are recorded in
[the acceptance report](acceptance-report.md). The production gate stays
off until they are accepted as limits of the supported range or covered
on a host that can run them.
