# Offline evidence index

This directory records the earlier offline phase. The subsequent [remote-host acceptance report](../v3-final/README.md) includes the complete regression runs and release decision.

All runs were local Linux/Python tests. `/dev/kvm`, `virsh`, and `qemu-img` were
unavailable. QGA/virsh/seed generator calls are mocked in the new recovery tests.
The SIGTERM and SIGKILL tests actually terminate a separate host-side Python
process; the simulated guest does not run in a VM.

| Evidence | Tested Git commit | Result |
|---|---|---|
| Archived offline output | `412ccb5251abc72b71a41649b391631b30401125` | Incomplete. 190 s timeout, exit 124, three failure indicators, no final traceback or summary. |
| Archived offline output | `412ccb5251abc72b71a41649b391631b30401125` | 952 passed, 1 skipped, 6 deselected. |
| Archived offline output | `0d123a2f19e743ca940fb5cbad630c472d5f0bb7` | 953 passed, 1 skipped, 6 deselected, exit 0. |

The complete-suite attempt used `timeout 190 python -m pytest -q tests -m 'not e2e' --tb=short`
in a detached fixed-commit worktree with the production gate OFF. No cause is
assigned to the incomplete run's failure indicators. It is not a passing run.
The related selection is reproducible via `sh tests/evidence/v3-phase-9-4/run-final-related.sh`
from the repository root. Its six deselections are the named expensive mock
NAT/Forward integration cases; this does not replace their independent rerun.
The final selection includes the new native-policy recovery and pending journal
tests. These overlapping runs must not be added together. The prior Phase 9
real-host evidence is historical, not a test of these changes.
