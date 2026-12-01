# ADR 0008: Native libvirt configuration and separate provisioning policy

Status: Accepted for v3 development; not activated in this batch.
Baseline: 8e7955e (v2.1.0).

Templates are complete create/clone inputs. Persistent libvirt configuration
owns CPU (including topology/pinning), memory, machine/firmware, disk device
settings and NIC attachment/MAC; storage owns virtual capacity; libvirt owns
autostart and NAT reservations. Live XML is observation, not persistent intent.
`/etc/kvm-vm/provisioning/NAME.yaml` will own image selection, IPv4/IPv6 and
cloud-init/maintenance policy. State v2 owns UUID, owned resource paths,
primary NIC identity (alias when available, otherwise MAC binding), source
provenance and instance ID, never a duplicate hardware specification.
Cloud-init files are generated artifacts. Guest runtime IP is observation.
No daemon, database, dual-write, XML extension or automatic reconciliation.

Reinstall must preserve persistent XML and UUID and replace only the owned
system disk and seed, preferably without undefining. Validate compatibility,
checkpoint/snapshot/bitmap/backing-chain/managed-save and job guards before
mutation. Preserve extra devices and data disks; stage replacement artifacts
and retain recovery evidence. Do not infer static IP from QGA.

## Cutover gate

Legacy lifecycle and companion commands still read effective YAML. Activating
new state while those commands are unchanged would be unsafe (including delete,
reinstall, snapshot and IP conflict checks). Phase 2 prepares immutable candidate
bundles only; no live record is switched and no template create behaviour changes.
Activation and native create must be integrated with all consumers before release.
No dual-write. Revalidate source hashes and domain identity at cutover; stale
candidates are not authoritative. Never auto-migrate during installation.

Legacy snapshot/backup readers must remain supported; recovery records must
capture configuration and state from the same point. New schema is not assumed
downgrade-compatible. Preserve original data; distinguish migration rollback
from rollback after subsequent resource changes.
