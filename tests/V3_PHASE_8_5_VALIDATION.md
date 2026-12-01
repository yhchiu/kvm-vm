# Phase 8.5 offline validation

Base `f3094bf`. No real KVM, virsh or qemu-img environment available. Mocked
hypervisor and backup commands plus real local temporary filesystem operations
are not proof of actual guest boot, backup streams or SELinux/AppArmor behavior.

Completed runs (overlapping test sets, not additive):

| Run | Result | Evidence |
| --- | --- | --- |
| New native cutover tests | 22 passed | `archived test output` |
| Related regression before final test additions | 223 passed | `archived test output` |
| Final native cutover and legacy restore tests (226748a) | 29 passed | `archived test output` |

The expanded `python -m pytest -q tests -m 'not e2e' --disable-warnings` run
was started in a detached isolated worktree at `2b302f5`, before the final
legacy-only guard. It was interrupted rather than completed within this
batch. Its partial progress shows failure indicators; no terminal summary or
failure tracebacks are available. See `isolated-expanded.txt`. Do not infer
that these failures are regressions or that they are the earlier NAT timeouts.
The four previously unresolved baseline integration cases and the final full
suite still require independent verification. No full-suite pass is claimed.

Production gate remains false. See Phase 8.5 handoff for acceptance matrix.
