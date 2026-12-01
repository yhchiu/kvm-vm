# Phase 0–2 development validation

Baseline: 8e7955e. No real KVM/libvirt in this environment.

Completed: 21 dedicated migration/foundation tests, included in 498 passed
in the final targeted run:

```
python3 -m pytest -q tests/test_native_migration.py tests/test_unit.py \
 tests/test_templates.py tests/test_guest_ip_tool.py \
 tests/test_configuration_drift.py tests/test_ip_conflict.py \
 tests/test_status_disk_capacity.py
```

Evidence: `archived test output`.

The full offline run started at baseline in the development worktree and
finished with **1160 passed, 4 failed, 3 skipped, 31 deselected** in 378.75s.
It was not isolated from subsequent source changes, so is not a definitive
baseline/final comparison. All four failures were subprocess timeouts (15s):
three NAT Forward integration tests and one NAT IP integration test. See
`archived test output` for exact test names.
The expanded regression run exceeded the execution time limit without final
counts. Repeat both full suites independently from immutable checkouts and
investigate the timeout causes before release. Do not claim full suite pass.

No native record activation or native create persistence implemented in this
batch; only staged candidate preparation. Real-host verification and release
are outstanding. Existing version remains 2.1.0.
