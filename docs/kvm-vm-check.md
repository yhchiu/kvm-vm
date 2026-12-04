# kvm-vm-check

English | [繁體中文](kvm-vm-check.zh-TW.md)

A standalone Python 3 tool for auditing local Linux QEMU/KVM hosts managed by libvirt and diagnosing whether guest discard (TRIM/UNMAP) is observed at the host storage and SSD layers. It distinguishes configuration capability from runtime evidence, rather than treating a successful guest `fstrim` as proof of SSD discard.

**Version:** 1.2.0. The default audit does not initiate TRIM or change VM/storage configuration. QMP queries are enabled by default for active domains; use `--no-qmp` for a conservative static-only audit (see Safety).

## Features

- Inventory all defined VMs, or report selected domains by name/UUID and optionally a disk target.
- Inspect local QCOW2 and raw file/block disks, libvirt XML discard settings, backing-chain indicators and live/persistent configuration differences.
- Resolve local filesystem and Linux block-device dependencies, including partitions, device mapper, LVM thin pools and Linux MD RAID; report discard capabilities, device models and cumulative counters.
- Inspect mount discard options, systemd `fstrim.timer` and service status where available, and shared storage endpoints.
- Read QEMU QMP per-disk unmap counters and, where available, the VirtIO-BLK QOM discard property. Parent-node statistics are reported separately, not summed.
- Compare snapshots of file allocation, QMP statistics and block discard counters during passive observation or opt-in Guest/Host FITRIM.
- Report host CPU and memory inventory; support JSON output, strict exit status and optional nominal memory headroom policy.

## Requirements and installation

Run on the Linux **host**, not inside a guest. Intended for local libvirt QEMU/KVM environments, such as Debian/Ubuntu or AlmaLinux/Rocky Linux. The original host/TRIM modes need no third-party Python modules. Drift mode uses PyYAML, already required by kvm-vm; no new suite dependency or pip installation is needed. Python 3.8+ is a practical baseline; the offline tests do not establish compatibility with every distribution or Python version.

| Component | Requirement |
| --- | --- |
| Python 3 | Required |
| `virsh` (libvirt client) | Required; access to the local QEMU connection |
| `findmnt` (util-linux) | Required for host/TRIM modes |
| `fstrim` (util-linux) | Required only for `--host-trim` |
| `lvs` (lvm2) | Optional; recommended for LVM hosts |
| `systemctl` | Optional; timer/service inspection on systemd hosts |
| PyYAML (`python3-yaml`) | Required only for `--drift` |
| QEMU Guest Agent | Required for `--guest-trim`; optional for Guest IP observations in `--drift` |

Debian / Ubuntu:

```sh
sudo apt install python3 libvirt-clients util-linux
# On LVM hosts:
sudo apt install lvm2
```

AlmaLinux / Rocky Linux:

```sh
sudo dnf install python3 libvirt-client util-linux
# On LVM hosts:
sudo dnf install lvm2
```

Install from the root of the kvm-vm repository:

```sh
sudo ./install.sh
kvm-vm-check --version
kvm-vm-check --help
```

The installer places the tool in `/usr/local/sbin/kvm-vm-check` by default. Use `PREFIX` to change the installation prefix or `CHECK_DEST` to set the exact executable path. For standalone installation or use without installing:

```sh
sudo install -Dm0755 tools/kvm-vm-check /usr/local/sbin/kvm-vm-check
sudo tools/kvm-vm-check --no-qmp
```

Use an account with sufficient libvirt and storage inspection privileges. The examples use `sudo` for the system libvirt connection; Host FITRIM explicitly requires root. For `qemu:///session`, run as the owner of the session rather than using `sudo` indiscriminately.

## Quick start

### 1. Audit all VMs (recommended for routine checks)

```sh
sudo kvm-vm-check --no-qmp
```

This is a static inspection of defined domains, including stopped domains. Omit `--no-qmp` to include available runtime QMP/QOM queries for active domains.

### 2. Inspect selected VMs or one disk

```sh
sudo kvm-vm-check vm01 vm02
sudo kvm-vm-check vm01 --disk vda
```

Domain UUIDs are also accepted. The tool still inventories the other domains for resource totals and shared-storage mapping.

### 3. Observe guest TRIM without a Guest Agent

On the host:

```sh
sudo kvm-vm-check vm01 --disk vda --watch 60
```

After the host reports that observation has started, run inside the Linux guest:

```sh
sudo fstrim -av
```

The script captures before/after snapshots over the observation window; it does not continuously trace each request. The `--watch` option alone does not initiate FITRIM.

### 4. Trigger guest FITRIM using QEMU Guest Agent

```sh
sudo kvm-vm-check vm01 --guest-trim
sudo kvm-vm-check vm01 --disk vda --guest-trim --mountpoint / --settle 10
```

This uses `virsh domfstrim`. The VM must be running with a working guest agent that supports the operation. `--disk` filters the observations only, not the guest agent's FITRIM scope. Use `--mountpoint` to request a specific guest filesystem.

### 5. Separate guest discard from Host FITRIM

```sh
sudo kvm-vm-check vm01 --guest-trim --host-trim --settle 10
# Without a Guest Agent (run fstrim in the guest during the watch window):
sudo kvm-vm-check vm01 --watch 60 --host-trim
```

The first phase measures guest activity; the second explicitly trims eligible host filesystems and measures each separately. The host operation trims the **entire selected filesystem**, not just VM-owned free space. It is not applicable to raw block disks without a host filesystem. Use a maintenance or low-traffic window.

### 6. Automation and JSON

```sh
sudo kvm-vm-check --no-qmp --strict --json > report.json
sudo kvm-vm-check --no-qmp --min-host-memory-gib 6
```

JSON output uses `schema_version: 1`; progress is sent to stderr. Inspect `summary`, `exit_code`, `vms`, `host`, and `phases`. JSON includes domain names, disk paths, host details and storage topology; treat reports as potentially sensitive. A CLI/dependency error or interrupted execution may not produce a JSON report.

## Configuration drift (`--drift`)

Pending IP operations are reported as `ip.operation_pending` / `MISMATCH` for
both legacy and native VMs, including unreadable journals. The audit does not
parse or disclose journal contents. Use [IP recovery](guest-ip.md#failure-handling)
to resolve the operation; the audit never recovers or clears it.

Use the separate, read-only mode for routine maintenance after `virsh`, guest tools, or `kvm-vm-ip` changes. The normal host/TRIM audit and its output/exit semantics are unchanged.

```sh
sudo kvm-vm-check --drift                       # all domains and registered VM records
sudo kvm-vm-check --drift web01 db01            # selected names or UUIDs
sudo kvm-vm-check --drift web01 --json --strict # automation
sudo kvm-vm-check --drift web01 --no-guest      # no Guest Agent queries
```

Example (abbreviated):

```text
=== web01 (running) ===
  MATCH    persistent    vm.vcpus: 2 -> 2
  MISMATCH live          vm.vcpus: 2 -> 4
  MATCH    persistent    vm.memory_mib: 4096 MiB -> 4096 MiB
  MISMATCH live          storage.disk_capacity_bytes: 40 GiB (42949672960 B) -> 80 GiB (85899345920 B)
  MATCH    persistent    network.bridge: "br0" -> "br0"
  MISMATCH guest-runtime network.ipv4: "192.0.2.10/24" -> ["192.0.2.20/24"]
  DHCP     guest-runtime network.ipv6: "dhcp" -> ["2001:db8::10/64"]
```

For legacy (state v1) records, the audit compares the **saved effective YAML** referenced by the `kvm-vm` ownership record (`/var/lib/kvm-vm/state/<name>.json`, or `KVM_VM_STATE_DIR` / `--state-dir`). It does not read templates, apply provisioning environment overrides, print cloud-init credentials, or import the main program for legacy records. Domains without ownership records are skipped, and registered records without domains are reported as drift. Legacy ownership records identify VMs by name, not immutable domain UUID; use the state directory belonging to the selected libvirt connection. For `qemu:///session`, explicitly select that session's separate state directory. The audit cannot certify ownership after an out-of-band same-name replacement.

| Area | Compared values / evidence |
| --- | --- |
| CPU | Current and maximum vCPUs, simple host CPU modes (custom CPU definitions and live host-model expansion skipped) |
| Memory | XML memory allocation and persistent currentMemory; not guest usage or live balloon target |
| Machine | QEMU machine type, with `q35`/`pc` aliases recognized; version-pinned types compared exactly |
| Storage | Disk count, managed system disk source/backing chain, bus/cache/discard, virtual byte capacity via `domblkinfo`; never file allocation or guest filesystem size |
| Network hardware | NIC count, mode, bridge/parent/libvirt network, direct attachment mode, MAC, NIC model |
| IPv4/IPv6 | Static address **and CIDR prefix** on the configured MAC, via QGA `guest-network-get-interfaces`; additional addresses do not cause drift |
| Autostart | Persistent libvirt autostart flag |

Persistent XML is checked even for stopped VMs; live XML is checked separately for active VMs. Disk capacity is queried for the identifiable managed disk only, using the active disk when running (including a visible snapshot backing chain). Missing chain evidence is `UNKNOWN`, not evidence of a disk replacement. Clones with no declared disk size skip the capacity comparison. The original tool's single-disk/NIC provisioning model is the baseline; extra devices are reported, never removed.

Guest IP observations are not a configuration manager: DHCP addresses are not compared to static addresses; disabled families are not asserted to have no addresses; IPv6 link-local addresses are excluded. A matching static IP does not prove Guest persistence, Gateway/DNS, DHCP method, RA/SLAAC, reachability or seed contents. Guest Agent failure, a non-running VM, a MAC mismatch or `--no-guest` makes a static IP `UNKNOWN`. NAT reservations and port forwarding are not checked here (use `kvm-vm-nat-ip` and `kvm-vm-forward`). Mounted seed image contents, guest network files, package configuration and backup metadata are out of scope.

| Status | Meaning |
| --- | --- |
| `MATCH` | The inspected field agrees with the saved definition |
| `MISMATCH` | A known difference (including intentional external changes) |
| `UNKNOWN` | Insufficient evidence to compare the field |
| `SKIPPED` | No applicable supported comparison |
| `DHCP` | Dynamic IP configured; observed address is informational only |
| `DIFFERENT` | Informational native Live vs Persistent difference; not a mismatch |

Drift JSON uses `schema_version: 2` (adds `record_version` for managed reports and `DIFFERENT` to the summary). It has `mode: "drift"`, `vms[].drift[]` (`field`, `scope`, `configured`, `observed`, `status`, optional `note`), `errors`, `summary`, and `exit_code`. Exit codes: **0** no proven mismatch or execution error; **1** mismatch; **2** CLI/dependency/inspection error (takes precedence); **3** strict mode with unknown fields or no managed VMs, without mismatch/error; **130** interrupted. Exit 0 is not certification of all configuration. Reports contain names, IPs and paths; handle accordingly.

No write, FITRIM, QMP, guest-exec, automatic reconciliation, lock acquisition or additional service is performed in drift mode. The result is a best-effort, point-in-time inspection, not an atomic snapshot: avoid running during create/reinstall/restore or external modifications; rerun after they finish. Use `virsh`, guest tools or `kvm-vm-ip` to make intentional changes, then reconcile the saved definition explicitly. Do not blindly overwrite it based on runtime observations.

### Native provisioning records (v3 development preview)

For state v2, the checker uses the UUID-bound ownership record and the matching
provisioning YAML, never a leftover effective definition. It loads the matching
installed `kvm-vm` core (or administrator-controlled absolute `KVM_VM_CORE`)
only for native records. State v1 and v2 can be audited together. Normal host/TRIM
mode remains standalone. The v3 production activation gate is still closed; do
not install staged migration records as live files.

Native checks cover domain UUID/name, managed disk source or visible backing
chain, seed attachment and owned host paths, primary NIC binding, static IP
address/prefix, host `meta-data` instance identity and `network-config` compared
to the policy renderer. Hardware is no longer compared to a YAML copy. Selected
live and persistent hardware values (CPU count, memory allocation, machine,
primary NIC attachment and device counts) are informational `DIFFERENT` when
unequal. Extra devices and storage expansion alone are not configuration errors.
A missing/invalid policy is an inspection error, not permission to use legacy data.

The native seed check only compares host-side generated files; the ISO contents
and live media inode are not read and remain `UNKNOWN`, so `--strict` can return
3 even for an otherwise matching native VM. The report does not prove guest
persistence, DNS/gateway reachability or complete hardware equivalence. Scope and
status are explicit in JSON. No auto-fix or new service is introduced.

## Command-line reference

| Argument | Description |
| --- | --- |
| `[VM ...]` | Domain names/UUIDs; omit to audit all defined domains |
| `--uri URI` | `qemu:///system` (default) or `qemu:///session`; local connections only |
| `--drift` | Separate read-only configuration drift report |
| `--state-dir PATH` | State directory for drift mode; defaults to `KVM_VM_STATE_DIR` or `/var/lib/kvm-vm/state` |
| `--provisioning-dir PATH` | Native policy directory; defaults to `KVM_VM_PROVISIONING_DIR` or `/etc/kvm-vm/provisioning` |
| `--no-guest` | Skip read-only Guest Agent IP query in drift mode |
| `--disk TARGET` | Filter one disk target, e.g. `vda`; exactly one explicit VM required |
| `--watch SECONDS` | Positive observation duration; one running VM required |
| `--guest-trim` | Request guest FITRIM via QEMU Guest Agent; one running VM required |
| `--mountpoint PATH` | Absolute guest mountpoint; requires `--guest-trim` |
| `--host-trim` | After guest observation, explicitly FITRIM eligible host filesystems; requires `--watch` or `--guest-trim` and root |
| `--settle SECONDS` | Wait after active trim (default: 5; nonnegative) |
| `--timeout SECONDS` | Timeout for each trim command (default: 300; positive) |
| `--no-qmp` | Skip QMP/QOM in static audit; incompatible with runtime observation |
| `--json` | Emit a structured JSON report |
| `--strict` | Return 3 for WARN/UNKNOWN in host audit; drift mode semantics above |
| `--min-host-memory-gib N` | Optional nonnegative nominal memory headroom policy; no default threshold |
| `--version`, `--help` | Print version or help |

If `--watch` and `--guest-trim` are both supplied, the watch duration is used after the guest command returns. Static audit has no required minimum free host memory threshold.

## How TRIM is verified

```mermaid
flowchart TD
    G[Guest filesystem: FITRIM] --> V[Virtual disk: discard feature / libvirt XML]
    V --> Q[QEMU block layer: per-disk unmap counters]
    Q --> I[QCOW2 or raw file: allocated bytes]
    I --> F[Host filesystem: online discard or periodic FITRIM]
    Q -->|Raw block disk| B[Host block layers: LVM / dm / MD / partition]
    F --> B
    B --> S[SSD candidate: completed discard counters]
```

The tool reads Linux block `stat` fields 12 and 14 (one-based): completed discard operations and discarded sectors (512 bytes per sector). It measures file allocation with `st_blocks * 512`, not the image's apparent size. QEMU statistics are measured separately at the front-end and parent nodes.

Host filesystem online discard and periodic FITRIM are both valid policies. With periodic trim, guest TRIM can reclaim QCOW2 allocation before any SSD discard is observed. LVM thin-pool `passdown`, `nopassdown`, and `ignore` are distinguished; pool capacity risk is a separate concern. Machine type alone does not establish VirtIO discard support.

## Interpreting results

| Status | Meaning |
| --- | --- |
| `OK` | Static capability/configuration check passed; not proof of runtime forwarding |
| `OBSERVED` | Positive runtime evidence was seen |
| `WARN` | Potential risk or an incomplete confidence condition |
| `FAIL` | Explicit configuration blocker or operation failure |
| `UNKNOWN` | Missing, ambiguous, reset or unsupported evidence |
| `SKIPPED` | Not applicable or intentionally not executed |

Common runtime messages:

| Message | Interpretation |
| --- | --- |
| `CORRELATED` | Per-disk QEMU unmap or image reclamation and SSD discard increased in the same interval; attribution is not proven |
| `QEMU_UNMAP_OBSERVED` | QEMU unmap increased but SSD discard was not observed |
| `IMAGE_RECLAIM_OBSERVED` | File allocation shrank; the source is not proven |
| `SSD_DISCARD_OBSERVED` | SSD candidate counters increased; originating VM is unknown |
| `HOST_DISCARD_OBSERVED` | Host FITRIM phase observed device-wide discard, not VM-specific |
| `INCONCLUSIVE` | No positive correlated evidence; not necessarily a failure |

For example, QEMU unmap and file reclamation without immediate SSD discard, followed by SSD discard in the Host FITRIM phase, is consistent with periodic host TRIM. It does not prove that the SSD operations correspond exactly to that VM's previously freed extents.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | No explicit FAIL or execution error; WARN/UNKNOWN may exist without `--strict` |
| 1 | One or more FAIL findings |
| 2 | CLI, dependency, execution or operation error |
| 3 | Strict mode with WARN or UNKNOWN, without higher-priority failure |
| 130 | Interrupted by the user |

**Exit 0 does not certify end-to-end TRIM.** In particular, a static audit does not exercise the data path.

## Safety and limitations

- The default audit does not write test data, change configuration or initiate trim. Read-only QMP commands through libvirt may still leave a `custom-monitor` taint record on some versions. Use `--no-qmp` for routine static audits if this matters; runtime modes require QMP.
- `--guest-trim` and `--host-trim` are opt-in active operations. FITRIM can increase storage latency; avoid repeated testing on a busy production host. A timeout does not guarantee the underlying operation has stopped.
- Device-wide SSD statistics include other VMs and host activity. Use a quiet observation window; simultaneous activity, already trimmed ranges and counter resets can affect results. No discard request tracing or NAND-level verification is performed.
- Concurrent writes, snapshots, backing chains, `discard_no_unref`, shared extents and image changes can mask allocation reclamation. A zero or negative allocation delta is not proof of failure.
- Supported local file filesystems are ext3/ext4, XFS and F2FS. Btrfs, ZFS, Ceph, NFS, external QCOW2 data files, loop/remote storage and complex or hidden hardware topologies are not fully resolved. Nonrotational endpoints are SSD candidates, not guaranteed physical devices.
- Older QEMU/kernel builds or insufficient permissions can make counters unavailable. QMP disk mapping and process continuity are best effort; the tool reports uncertainty instead of substituting zero for unavailable data. RAID/DM graphs may include metadata branches.
- `fstrim.timer` being active is not proof of a successful run or mount inclusion. Manual or alternative scheduled trim may exist. The tool does not auto-enable discard or change LVM/RAID policies.
- CPU/memory totals are inventory estimates, not utilization or performance measurements. No real KVM + SSD end-to-end validation has been completed for this version.

## Development and testing

```sh
python3 -m py_compile tools/kvm-vm-check tests/test_kvm_vm_check.py
python3 tests/test_kvm_vm_check.py
python3 tests/test_configuration_drift.py
# Or: python3 -m pytest tests/test_kvm_vm_check.py -q
```

The original 14 offline unit tests and 18 configuration drift tests use fixtures/mocks; they do not issue real VM, QMP or FITRIM commands. Validate on a noncritical KVM host before relying on runtime diagnostics in production.

```text
tools/kvm-vm-check
tests/test_kvm_vm_check.py
docs/kvm-vm-check.md
docs/kvm-vm-check.zh-TW.md
```

## License

See the main project’s [LICENSE](../LICENSE). The original standalone check tool did not specify separate license terms; this integration does not change its licensing.
