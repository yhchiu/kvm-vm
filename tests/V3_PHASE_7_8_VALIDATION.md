# Phase 7–8 development validation

Baseline: `16f3828`. Implementation: `fc90c0f`. Native cutover remains disabled.
This is partial offline implementation, not a release candidate.

## Targeted tests

`python -m pytest -q tests/test_native_recovery.py tests/test_native_migration.py tests/test_native_lifecycle.py tests/test_native_companions.py tests/test_snapshot.py tests/test_restore_recovery_point.py tests/test_backup_check.py tests/test_install_sh.py`

Result: **223 passed in 19.75s**. Evidence: `archived test output`.
An earlier intermediate regression run passed 147 tests; see `initial-regression.txt`.

## Fixed-checkout broader suite

Run from a separate immutable worktree at `fc90c0f`:

```sh
python -m pytest -q tests -m 'not e2e' -k 'not test_preflight_failures and not test_full_lifecycle_hooks_drift_and_rebuild and not test_file_input_live_ip_warning_orphan_and_hook_safety and not test_static_ip_matrix_shifted_range_and_edge_cases and not test_pin_from_lease_modify_unpin_and_orphan_cleanup and not test_validation_and_forward_cross_protection' --disable-warnings
```

Result: **1234 passed, 1 failed, 3 skipped, 37 deselected, 16 warnings in 167.90s**.
Evidence: `archived test output`.
The one failure was `test_ctrl_c_and_sigterm_are_ignored_while_the_guest_is_frozen`:
its assertion incorrectly assumed the original SIGINT handler was not SIG_IGN.
The background test invocation inherited SIG_IGN. The same test passed in a
foreground invocation at the fixed checkout. The assertion has been corrected
to compare both restored handlers to the actual original handlers, without
changing runtime code. The corrected test passed with a normal SIGINT handler
and with explicit SIG_IGN (`signal-normal.txt`, `signal-ignored.txt`). The full
suite was not rerun after this test-only change; do not claim a full suite pass.

## Earlier baseline timeouts

Separate worktree at `8e7955e`:
`python -m pytest -q tests/test_forward_tool.py::test_preflight_failures tests/test_nat_ip_tool.py::test_validation_and_forward_cross_protection`

Result: **2 passed in 108.00s** (`isolated-baseline-two-integration.txt`). These
are two of the six previously omitted cases, not the four previously observed
timeout failures. Those four still require independent baseline and final
verification; the six were excluded from the broader final run above. No
complete baseline/final comparison has yet been established.

## Limits

No virsh, qemu-img or /dev/kvm in this environment. Native operation tests
use simulated domain calls and real local files. No real guest reboot,
Snapshot merge, native cross-host disk restore, cross-OS reinstall, or race
acceptance was executed. Native management mapping is not a restore writer.
Legacy restore path remains and refuses native bundles. See
the historical handoff for remaining release gates.
