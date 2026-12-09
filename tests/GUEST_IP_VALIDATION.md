# Guest IP development validation

Base: `v2.1.0` (original commit `67a590b`). Development branch:
`feat/guest-ip-maintenance`.
No release tag or core version bump was made before real-host acceptance.

## Observed offline results

- `python -m pytest -q tests/test_guest_ip_tool.py`: **19 passed** (rerun after final CLI refinements).
- `python -m pytest -q tests/test_guest_ip_tool.py tests/test_ip_conflict.py tests/test_maintenance.py tests/test_install_sh.py tests/test_unit.py tests/test_macvtap.py`: **555 passed** in 17.51 s (before final CLI preview/gateway refinements).
- The original development diff passed `git diff --check 67a590b..HEAD`.
  To check your current branch against the rewritten baseline, run
  `git diff --check v2.1.0..HEAD`.
- `python -m py_compile kvm-vm tools/kvm-vm-ip`: passed.
- Broader `python -m pytest -q -m 'not e2e'`: started but stopped before completion. Three failures were observed in `test_forward_tool.py` (`test_full_lifecycle_hooks_drift_and_rebuild`, `test_file_input_live_ip_warning_orphan_and_hook_safety`, `test_static_ip_matrix_shifted_range_and_edge_cases`). The forward tool and its test source are byte-for-byte unchanged from the baseline. A separate rerun did not finish before packaging, so the failure cause and reproducibility on the baseline are not established. Do not interpret this as an all-suite pass.

## Not validated

There is no `/dev/kvm` or `virsh` in this container. Real Guest QGA mutation,
DHCP/RA/DAD, real CD-ROM exchange, SELinux labels, reboot persistence,
reinstall and external reachability are unverified. Tests simulate the
backend planning and media exchange, not live libvirt. Run the matrix in
[GUEST_IP_ACCEPTANCE.md](GUEST_IP_ACCEPTANCE.md) before production deployment.
