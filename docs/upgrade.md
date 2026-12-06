# Upgrading managed VMs from state v1

Install matching core and companion binaries together. Installation updates the
programs and vendor templates. Existing managed VMs continue using their
effective definition and v1 state. Version 3 enables native creation and explicit migration activation.

## Before installation

Inventory running and inactive domains with `virsh list --all`. Record inactive
XML, live XML for running guests, attached devices, snapshots, backing chains
and checkpoints. Record guest identity, addresses, routes and service health.
Make a recoverable private backup of each disk and its matching cloud-init
directory, state, effective YAML, templates and host policy. Use a supported
quiesced backup or a shut-off guest. Verify the chosen recovery point can be
restored. Preserve custom directory settings when installing the new tools.

Migration requires a trusted effective definition and matching managed state
version 1, a unique primary MAC in the domain, the canonical disk and seed, and
the recorded instance ID. These records exist in the initial tracked revision
and the v2.0.0 and v2.1.0 tags. A guest created with the v2.0.0 CLI retained its persistent XML and seed through migration and repeated activation, then booted successfully. Check the records of each actual VM. Custom
locations must agree with the configured directories. A template by itself
cannot establish ownership. Inventory by domain as well as by state because
`--all` enumerates state files. Use `status NAME` for a domain missing from the
managed inventory. Retrieve missing records from a verified backup or continue
managing that domain directly through libvirt until ownership is established.

A guest built by the initial 1.0.0 CLI also completed live migration with its boot ID and SSH access intact. Verify the original guest login before migration. On the Ubuntu 24.04 image, the historical cloud-init configuration failed to create a user named `admin` because that group already existed.

## Inspect and stage

```sh
kvm-vm migrate status --all
kvm-vm migrate status NAME
kvm-vm migrate prepare --all --dry-run
kvm-vm migrate prepare NAME --yes
kvm-vm migrate status NAME
```

READY identifies a legacy VM whose current inputs can produce a candidate.
STAGED identifies an inactive matching bundle in `STATE_DIR/migrations/NAME`.
It contains copies of the original state and definition, the captured XML,
candidate state and provisioning, and a digest manifest. Use
`migrate prepare --all --yes` for batch staging. A batch may succeed for some
VMs and return a failure for another. Inspect each result.

For BLOCKED, inspect the named path or resource. Compare UUID, MAC, disk, seed
and instance ID against the captured records. Resolve pending IP operations
through the recovery command. Preserve snapshot or backing-chain dependencies
with their owning tools. Review relative image or key references. Archive an
obsolete candidate privately outside the migrations directory before repeating
prepare. Review runtime IP differences with the administrator. Migration retains
the saved IP policy and takes hardware from libvirt.

## Activate and verify

In a cutover-enabled lab, run `kvm-vm migrate activate NAME --yes`, followed by
`kvm-vm migrate status NAME`. For an approved batch use
`kvm-vm migrate activate --all --yes` and inspect individual statuses.
The writer publishes provisioning first, then atomically replaces the state.
State v2 selects native management. ACTIVE reports a native state with verified
network identity. Compare guest uptime and services, domain UUID, MAC, XML,
disk and seed identities, and guest networking with the preflight capture.
Hardware settings remain in libvirt. Provisioning contains initialization and
maintenance policy. Test a recovery point before archiving old effective YAML.

If activation stops while state is still v1, preserve the candidate and
inactive provisioning. Quiesce writers, verify the active state and all files
against the candidate, and archive the verified inactive policy privately
before retrying. Investigate any mismatch. State v2 requires valid native
provisioning; repair that contract from a verified matching backup.

## Recovery and software downgrade

A staged candidate can be archived while v1 is active. After activation,
subsequent native changes can invalidate the old YAML and disk/seed pairing.
A software downgrade needs a tested, consistent pre-upgrade recovery point
including disk, XML, configuration and management records. Account for guest
data written since that point. Restore legacy backups through the legacy
restore workflow on a legacy-only destination, verify the restored VM, then
stage migration. Preserve snapshot metadata and its complete disk chain
together. Coordinate external backup engines with all lifecycle writers.
