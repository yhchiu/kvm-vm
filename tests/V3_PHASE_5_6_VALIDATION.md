# Phase 5–6 offline validation

Baseline `f881149`. Production native cutover remains disabled.

Final command:

```sh
pytest -q tests/test_native_companions.py tests/test_native_lifecycle.py \
  tests/test_native_migration.py tests/test_unit.py tests/test_maintenance.py \
  tests/test_reset_password.py tests/test_identity_cli.py \
  tests/test_monitoring_identity.py tests/test_snapshot.py \
  tests/test_configuration_drift.py tests/test_guest_ip_tool.py \
  tests/test_ip_conflict.py tests/test_kvm_vm_check.py \
  tests/test_status_disk_capacity.py tests/test_forward_tool.py \
  tests/test_nat_ip_tool.py \
  -k 'not test_preflight_failures and not test_full_lifecycle_hooks_drift_and_rebuild and not test_file_input_live_ip_warning_orphan_and_hook_safety and not test_static_ip_matrix_shifted_range_and_edge_cases and not test_pin_from_lease_modify_unpin_and_orphan_cleanup and not test_validation_and_forward_cross_protection' \
  --disable-warnings
```

**764 passed, 6 deselected in 13.73s.** Includes 16 new tests in
`test_native_companions.py`. See `archived test output`.
The excluded NAT/forward cases are long-running mocked integration tests, not
verified regressions or successful results. Previous timeout findings are still
unresolved. The entire suite and independent baseline comparison have not been
completed. No actual virsh, QGA, qemu-img or KVM guest operations were exercised;
the filesystem fixtures and simulated calls are not real-host acceptance.
See the Phase 5–6 handoff for release blockers.
