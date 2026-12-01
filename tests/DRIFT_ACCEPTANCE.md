# Configuration drift acceptance

Baseline: `fbe25c8` (guest IP maintenance branch, kvm-vm 2.1.0).
New tool version: kvm-vm-check 1.1.0. No release tag or core version change.

## Offline validation

The following commands completed successfully in the development environment:

```sh
python3 -m py_compile tools/kvm-vm-check tests/test_configuration_drift.py
python3 -m pytest -q tests/test_configuration_drift.py tests/test_kvm_vm_check.py \
  tests/test_guest_ip_tool.py tests/test_status_disk_capacity.py \
  tests/test_install_sh.py tests/test_ip_conflict.py
```

Result: **105 passed**, including 18 new drift tests. These use fixtures and
mocked libvirt calls; they do not establish real-host compatibility. Neither
`virsh` nor `/dev/kvm` was available. The full repository test suite was not
rerun. The previous guest-IP validation report remains unchanged.

## Real-host acceptance (not yet executed)

Use disposable VMs on a non-production Linux KVM host, with working QGA.
Capture the baseline and the result after each deliberate external change:

```sh
sudo kvm-vm-check --drift --json --strict > drift-report.json
```

1. Create managed single-NIC Bridge, Macvtap and NAT VMs; check clean definitions,
   autostart, canonical machine aliases, static IPv4/IPv6 and DHCP observations.
2. Change persistent CPU/memory via virsh; separately change live vCPU count
   where supported. Check reported scopes. Change balloon target only and
   confirm that live currentMemory is not compared as persistent memory.
3. Grow the disposable system disk; compare virtual capacity (not physical file
   size). Test stopped VM, visible snapshot backing chain, absent chain evidence,
   and an additional disk. Verify no storage writes from the checker.
4. Change bridge, Macvtap parent or MAC in a disposable domain. Check network
   mismatch; verify IP comparison is unknown when the NIC cannot be matched.
5. Modify static IPv4 and IPv6 from inside a guest, including a prefix-only
   change. Check mismatch, extra IPv6 addresses, and restoration after deliberate
   synchronization using guest tools / kvm-vm-ip. Verify DHCP is informational.
6. Stop the guest, stop its QGA, and use `--no-guest`. Verify UNKNOWN and strict
   exit 3 if no other mismatch/error exists; verify offline hardware comparisons.
7. Test an unmanaged domain, a stale ownership record with no domain, malformed
   effective YAML, unknown selector, and permission failure. Verify exit codes
   and confirm credentials do not appear in text/JSON errors.
8. Compare hashes of effective definitions, state files, guest network files and
   seed media before and after a quiescent drift audit; no configuration writes,
   guest-exec, QMP or TRIM should occur. Review the command trace.
9. Run the original host audit (`--no-qmp`) and existing TRIM diagnostics on a
   suitable lab host; confirm original mode/output/exit behavior is preserved.

Save JSON/text reports, relevant libvirt XML, command logs, exit codes and OS,
libvirt/QEMU versions. Redact credentials and unrelated customer information.
