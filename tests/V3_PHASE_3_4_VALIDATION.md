# Phase 3–4 offline validation

Baseline 533137c. Native activation remains disabled in the application.

Final targeted command (after the last source change):

```sh
pytest -q tests/test_native_lifecycle.py tests/test_native_migration.py \
  tests/test_unit.py tests/test_maintenance.py tests/test_reset_password.py \
  tests/test_identity_cli.py tests/test_monitoring_identity.py tests/test_snapshot.py \
  tests/test_configuration_drift.py tests/test_guest_ip_tool.py tests/test_ip_conflict.py \
  --disable-warnings
```

Result: **719 passed in 13.21s**. Includes 22 native lifecycle tests and 21
migration tests. Native tests exercise a real local filesystem and simulated
hypervisor/image commands; they do not exercise actual qemu-img or libvirt.
See `archived test output`.

An expanded attempt including `test_reinstall_signals.py` and
`test_install_sh.py` was terminated at the tool's 200-second limit with progress
beyond 93%, no terminal summary. No pass count or successful full-suite claim
can be made from that run. Raw output is in `interrupted-expanded.txt`.
The earlier Phase 0–2 baseline timeouts remain unresolved; isolated full
baseline/final validation is deferred. Python compilation and git diff check
passed. No real-host tests were executed; virsh, qemu-img and /dev/kvm were not
available. See the historical handoff for outstanding safety and
compatibility work. Do not activate migration or release v3 on this evidence.
