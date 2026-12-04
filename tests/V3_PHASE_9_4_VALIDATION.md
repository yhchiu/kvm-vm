# Phase 9.4 — guest IP recovery (development, not released)

This phase addresses the real-host Phase 9 finding that SIGINT can leave
Guest IP changes applied with old provisioning and seed. Prior real-host
reports in `docs/plans/20261202_phase9-acceptance/` are historical evidence,
not verification of this implementation. The production cutover remains OFF.

## Offline validation

`tests/test_guest_ip_recovery.py` exercises real temporary host files with
simulated QGA, virsh, seed generation and media state. Its SIGTERM and SIGKILL
cases terminate a fresh actual host-side Python process, not a VM or QEMU.
A separate native-policy regression in `test_native_companions.py` exercises
State v2 and the actual provisioning writer. The previous seed/media tests
remain in `test_guest_ip_tool.py`.

Evidence and final run results are recorded in `tests/evidence/v3-phase-9-4/`.

| Run | Result |
|---|---|
| New recovery module | 21 tests (parameterized cases), plus one new native recovery regression |
| Final targeted run (overlaps related selection) | 87 passed |
| Fixed final related selection at `0d123a2f19e743ca940fb5cbad630c472d5f0bb7` | 953 passed, 1 skipped, 6 deselected (35.18 s) |
| Complete non-E2E attempt at `412ccb5251abc72b71a41649b391631b30401125` | Timed out at 190 s, exit 124; three failure indicators without a completed traceback/summary |

The six deselected cases are listed in the saved command. Their failures or
successes must not be inferred from the related selection. The original Phase 9
full suites passed on the remote host before this change; both gate modes must
be revalidated on the final release candidate.

No KVM E2E or actual cloud-init seed generation is asserted by these tests.

## Required independent real-host acceptance

Use the same trusted/matching core and companion versions in an isolated lab,
with Native Cutover enabled only in the lab branch. Repeat for legacy and native
VMs. Record commands, exits, actual Git HEAD, XML, before/after provisioning,
network-config/seed SHA256, guest persistent settings, runtime routes/addresses,
QGA process/lock state and journal/marker evidence (redacted). Do not disclose
real private keys or credentials. Test:

1. Normal success and dry-run on Bridge and Macvtap; no orphan journal or stage.
2. Interrupt before QGA dispatch, after dispatch before result, after guest
   apply, after policy publication, between eject/rename/insert/config update,
   and during final cleanup. Include SIGINT, SIGTERM, SIGKILL, QGA timeout,
   ENOSPC and failed/timeout media RPCs. Validate phase evidence without
   assuming it proves actual Guest/Host state.
3. Verify old delayed QGA execution cannot apply after the guest fence; hold
   the guest maintenance flock deliberately and verify recovery refuses while
   it is busy. Reboot the guest during a pending operation and recheck markers.
4. Resume and rollback-to-saved-policy for IPv4/IPv6 static/DHCP, both families,
   config-only and no-seed-update. Verify old disabled-family rollback refuses
   rather than inventing a disable operation. Repeated interrupted recovery must
   be safe. Verify Netplan, ifupdown and NetworkManager persistent state and
   actual routes, DNS and post-reboot addresses; the tool only asserts address
   and explicit gateway presence. Repair unsupported/partially broken backends
   through console before retrying; do not clear the journal on failure.
5. Verify stale lock runbook after SIGTERM/SIGKILL/host reboot; never remove
   a live lock. Verify recovered seed target, canonical file, generated network
   config and actual mounted ISO contents. Instance ID/user-data/meta-data
   must remain unchanged. After a full guest shutdown/start and reinstall,
   policy must still take effect.
6. Verify unexpected UUID, MAC, ownership, non-IP policy, seed input or media
   changes are rejected. Corrupt/missing records must fail closed. Test that
   pending IP operations block core lifecycle, IP, NAT IP and Forward writes
   across the shared state directory, while drift/read-only reports remain
   usable. Verify both old/new IPs cannot be reallocated through these tools;
   coordinate external virsh and backup programs separately.
7. Finish Phase 9's remaining matrix: Macvtap runtime with safe isolated
   parent/changed parent, IPv6 DHCPv6 transitions, Ubuntu Netplan, Alma/Rocky
   NetworkManager, host reboot/forward persistence with operator authorization,
   full central monitoring/remote write and tenant isolation, plus both gate
   modes' final complete offline suite. Recheck historical architecture baseline
   when appropriate. Include redacted raw evidence, not only hashes.

The journal is a recovery intent record, not a distributed transaction.
Rollback means reapplying the prior saved IP policy, not restoring arbitrary
original guest files or exact original ISO bytes. Guest-side fence markers are
retained; do not delete while delayed operations are possible. A separate
manual recovery remains necessary for unsupported guest configurations or
external edits that make ownership unverifiable. See `docs/guest-ip.md`.

Do not enable the production cutover or tag v3.0.0 until independent acceptance
closes all outstanding release blockers.
