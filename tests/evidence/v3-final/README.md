# Phase 9.4 release acceptance

**Release decision: preview.** Keep the production native cutover gate off.
RHEL-family IP maintenance uses a reboot. The previous live preflight failed on all six tested AlmaLinux and Rocky Linux images. Cold IPv6 neighbor discovery failed with the default Macvtap receive filters.
Bidirectional IPv6 passed with explicit filter propagation on an isolated trusted guest. Several failure and upgrade
cases also lack independent real-host evidence.

## Revisions and regression counts

The branch is `feat/guest-ip-recovery`. Intake was
`f7ed5c3b8686ed3a94d809029550fc2adff3d3c9`. The earlier tested production revision
was `033ef80c92d2e960851919e87e19af2831189d53`. The lab-only native worktree
was `0dc5629e0dc8b5d0c0541867f368ee8b69992854`. The delivery receipt next to
the ZIP identifies the final documentation commit, tree and patch verification.

| Remote offline suite | Passed | Skipped | Deselected | Duration |
| --- | ---: | ---: | ---: | ---: |
| v2.1.0 | 1145 | 1 | 31 | 63.04 s |
| Intake | 1330 | 1 | 31 | 103.61 s |
| Earlier candidate, gate off | 1340 | 1 | 31 | 62.75 s |
| Earlier candidate, lab gate on | 1340 | 1 | 31 | 66.51 s |
| Final candidate, gate off | 1356 | 1 | 31 | 77.63 s |
| Final candidate, lab gate on | 1356 | 1 | 31 | 63.47 s |

These are independent runs of `python3 -m pytest -q -m "not e2e"`. The opt-in
live bridge check was skipped and E2E cases were deselected. The two candidate
runs used umask 077. The historical three failures from a time-limited run
could not be individually attributed from the surviving records.

The final code revision was `116841432501df8c00331d00f96040716ef97b99`. Its native lab copy changed only the cutover constant. The regression rerun used checkout-equivalent file modes. An earlier test archive had group-writable example templates, and all nineteen template validation tests correctly rejected them.

## Real-host results

The remote host ran Debian 13, kernel 6.12.118, libvirt 11.3, QEMU 10.0 and
virtnbdbackup 2.28. Traffic used private libvirt networks. The Macvtap guest
ran in nested KVM with two separate virtual PCI Ethernet interfaces. Central
monitoring ran on its own five-VM Ubuntu 24.04 lab. The Debian 13 guest
image SHA256 was `c0f41265017c18124897401ccdd335dd4e1a0c262092384d5e6723855acb7446`.
See `guest-images.sha256` for the other four catalog images.

| Gate | Result | Observations and evidence records |
| --- | --- | --- |
| IP journal and recovery | Real-host verified for the exercised boundaries | Legacy and native writers were interrupted before and after dispatch, after guest apply, after saving policy, after eject/insert and before cleanup. Rechecked the guest and journal following recovery. See `run2-*`, `media-*`, `native-ip/` and `disk-before-dispatch/`. |
| Delayed QGA and stale lock | Real-host verified for replay and lock contention | An after-dispatch kill left a stale host lock. The guest lock refused concurrent recovery. After rollback, replay of the old request failed the guest token check. The marker was mode 0600. Retention of markers and backups requires operational planning. |
| Repeat interruption | Real-host verified with a transient observation | Interrupted resume, rebooted the guest, then retried rollback. IPv4 matched immediately. IPv6 was absent at the first check and matched on the later independent check. The guest reboot and recovery ordering was not timed against a guest boot ID in this run. A separate real guest with a saved disabled IPv6 family rejected automatic rollback after a before-dispatch interruption. Journal, seed and saved policy digests survived the refusal. Resume then applied and verified the requested static IPv6 policy. See `recovery-again/` and `disabled-recovery/`. |
| Pending writer guard | Partial real-host coverage | Create, clone, reinstall, delete, snapshot operations, migration prepare, native backup capture, IP set and actual NAT/forward writes refused. The native and standalone legacy restore entry points both verified their sealed sets on a separate host and refused the pending journal before disk reconstruction. In an isolated state directory with two valid journals claiming the same IP, resume and rollback refused for either VM, both policies and journals stayed byte-identical, and a further IP set refused. A separate simultaneous allocation race produced one owner. The losing process refused on the lock and, once retried, reported the winner’s saved address. Status, monitor, a loopback exporter scrape and independent TCP/UDP traffic remained available. See `multi-pending/`, `allocation-race/`, `restore-guard/` and `pending-readonly/`. |
| Seed and provisioning | Real-host verified for selected cases | Guest-visible ISO contents checked. One real post-eject failure reproduced and recovered using the original journal. Immutable provisioning induced a write error. A full 1 MiB tmpfs in a private mount namespace produced real ENOSPC during config-only/no-seed publication. The original policy digest survived and rollback succeeded after space was freed. In a separate live case the agent was stopped inside the guest. Recovery refused, preserved the journal byte-for-byte and succeeded after the agent restarted. See `enospc/` and `agent-offline/`. A second publication with over 12 KiB of policy data and 4 KiB available failed safely with the prior digest intact. The exact kernel write return length was not traced. A connected QGA process held in a stopped state timed out after 10 seconds. Recovery preserved the journal digest and succeeded after the agent resumed. Stopping the real virsh eject and insert clients in separate runs triggered their 20-second timeouts. Each rollback succeeded. The final guest-mounted ISO matched all three host cloud-init inputs. See `agent-timeout/` and `media-timeout/`. |
| Debian 12, Debian 13, Ubuntu 24.04 | Real-host verified for selected netplan paths | IPv4/IPv6 addressing, seed and recovery observed. Debian 12 and Ubuntu exercised dual-stack static/DHCP transitions and post-reboot checks. Multipath gateway verification required a code fix. Full backend-by-family RA, DNS, DAD and drift matrix remains open. |
| AlmaLinux and Rocky Linux 8.10 and 10.3 | Failed read-only preflight | On all four x86_64 GenericCloud images, guest-info reported both execution RPCs disabled. After temporarily enabling just those RPCs, a direct read-only QGA invocation of `/usr/sbin/ip -j addr show` failed with permission denied. The enforcing audit policy denied execute from virt_qemu_ga_t to ifconfig_exec_t. Both 10.3 product previews reached that same error. AlmaLinux 8.10's preview stopped at the Python subprocess text argument. Stock Rocky Linux 8.10 lacked python3. Installing its distribution Python 3.6.8 reproduced the text argument failure. Each guest's original RPC configuration and flags were restored. See `el810/`. |
| AlmaLinux 9 and Rocky Linux 9 | Failed live, passed config-only | The default QGA RPC filter blocked execution. After enabling both execution RPCs, enforcing SELinux denied the network inspection command. A second run on each image enabled both RPCs, reproduced errno 13 during the read-only preview, then restored the original configuration byte-for-byte. Both guests reported Enforcing with the unconfined-agent boolean off. Audit records showed denied execute from virt_qemu_ga_t to ifconfig_exec_t. See `el9-policy/`. |
| RHEL-family reboot-only changes | Real-host verified on six guests | Four previously provisioned 8.10 and 10.3 guests retained their old IPv4 after an ordinary seed refresh and reboot. After enabling the cloud-init network boot event once inside each guest, reboot applied the requested address. Fresh AlmaLinux 9 and Rocky Linux 9 guests received the boot setting through ordinary creation. The final CLI preserved each running address, then SSH confirmed a new boot ID and the host check matched the requested IPv4 on all six. A separate IPv6 change stayed pending until reboot on each guest, after which both address families matched and IPv4 SSH worked. An address already reserved by another VM was rejected during the first IPv6 run. See `el-reboot/`. Red Hat branded images were not tested. |
| Macvtap consent | Real-host verified | The persistent change on a shut-off guest succeeded only after interactive lowercase `yes`. The terminal showed the target guest, parent and filter permissions. Attempts with `y`, `YES` and `no` were rejected. See `el-reboot/consent/`. |
| Macvtap | Conditional pass, default fails cold IPv6 discovery | IPv4 traffic worked in both directions. Guest IPv6 reached its neighbor, but the external neighbor could not reach the guest static address. Captured neighbor solicitations. Parent change, guest recovery, reinstall and deletion exercised. On a fresh guest, the external gateway could initially ping IPv6. Clearing its neighbor entry reproduced the failure. A peer in an independent namespace also failed. Enabling libvirt virtio receive-filter propagation on that guest added the solicited-node multicast membership on the host macvtap device. Both peers then reached the guest with cold caches, and IPv6 SSH verified the return path. Restoring the original XML reproduced the cold IPv6 failure while IPv4 still worked. See `macvtap-evidence/` and `macvtap-peer/`. |
| Upgrade from v2.1.0 | Real-host verified for bridge, NAT and Macvtap | Created guests using the old CLI. Gate-off installation preserved legacy state/definition. Single and batch migration exercised mixed READY/ACTIVE guests. Compared persistent XML and seed across activation. Macvtap migrated in nested KVM. A separate mount namespace over real v2.1.0 NAT records reproduced a stale candidate and killed activation immediately after publishing provisioning. State v1 remained byte-identical. Retry refused both the stale lock and the inactive policy. Archiving each verified artifact in turn allowed activation. Additional private mount namespace runs interrupted activation after publishing the inactive policy. SIGINT exited 130 and released the lock, SIGTERM exited 143 and left a verified stale lock, and ENOSPC during state publication exited 1 and released the lock. All retained state v1 and the matching staged policy. Reviewed retries reached ACTIVE. See `migration-failure/` and `migration-interrupt/`. |
| Earlier released formats | Verified for the exercised images | A v2.0.0-created guest migrated, accepted a repeated activation and booted Ubuntu 24.04. A guest created with the initial 1.0.0 CLI (revision `84ff469`) kept the same running SSH session capability, boot ID, persistent XML and seed across activation. On a separate 1.0.0-created image the requested user named `admin` conflicted with an existing group. QGA confirmed the guest booted but cloud-init reported user creation failure and SSH refused the key. The successful early-version case used a fresh, nonconflicting account. See `migration-v10/`, `migration-early/` and `migration-v20/`. |
| Hardware changes before migration | Real-host verified | On a powered-off v2.1.0 guest, changed the persistent vCPU and memory settings, CPU affinity, disk IOPS limit, bridge and disk capacity, and attached a data disk. Persistent XML matched byte-for-byte through migration and native reinstall. The booted guest reported three vCPUs, a 42 GiB system disk and the original data marker. The drift check returned zero mismatches, one unknown and one skipped item. See `migration-hardware/`. |
| Earlier or irregular installations | Incomplete | No verified blanket support for pre-v2.1 installations, missing artifacts or every manually changed XML configuration. Eleven isolated damaged or incomplete inputs derived from a real v2.1.0 guest refused staging and preserved the original state. These included missing seed or state, wrong schema, MAC, disk and instance ID, stale directory, invalid YAML, relative image, existing policy and pending journal. See `migration-refusals/`. The full migration crash and rollback matrix remains open. See the bilingual upgrade runbook. |
| Reinstall | Real-host verified for two cases | Debian 13 to Ubuntu 24.04 preserved domain identity, hardware and the data-disk marker. Same-OS Macvtap reinstall retained its dual-stack policy. |
| Backup and restore | Real-host verified for selected points | Created a legacy full backup and a native full plus two incremental points. Restored the full and native point 1 to a separate nested host. Boot and marker checks passed. Restored legacy guest subsequently migrated. |
| Isolated lifecycle E2E | 17 passed in 1174.28 s | Ran the snapshot, password-reset and recovery E2E modules on Debian 13 with dedicated management paths. See `isolated-lifecycle-e2e.log`. |
| Native clone and snapshot | Real-host verified after retry | Shut off the Ubuntu source, cloned it, checked the distinct UUID and booted both guests. The first rollback stopped during the final overlay reference scan when another lab removed an unrelated domain. After verifying the base disk and absent metadata, the documented cleanup completed and the guest returned the original marker. A fresh rollback and delete preserved the expected pre-snapshot and post-snapshot markers respectively. See `native-lifecycle/`. |
| Host reboot with pending journal | Real-host verified | Physical host boot ID changed. Journal bytes survived, the guest autostarted, resume completed and the seed stayed attached. See `pending-reboot/`. |
| Normal physical reboot | Real-host verified for forwarding and autostart | The boot ID changed. Both test VMs autostarted with the same UUIDs and seed hashes. The independent peer received an SSH banner through TCP forwarding and its expected UDP reply before and after reboot. The reserved IP matched the live lease. Both hooks and firewall chain order were healthy after boot. The monitoring lab had autostart disabled. After starting its original networks and guests, both registered writer identity digests matched their pre-reboot values. See `reboot-network/`. |
| Monitoring | Real-host verified on Ubuntu lab | All nine integration scenarios passed. Tenant handoff replayed seven records for A, observed four samples for B, rejected the revoked credential with HTTP 401 and preserved A history. The initial Debian 13 monitoring lab did not boot successfully. |
| Full drift and fault matrices | Incomplete | In an isolated state copy for a live native guest, the drift exit codes were 0 with a clean state, 1 for a damaged journal, 0 after removal of the fixture and 3 for strict mode with the guest query disabled. The damaged input canary was absent from the output. Broad offline coverage and selected real cases do not verify every concurrent change, dependency, external writer, process crash or live fault in the acceptance specification. |

## Open release conditions

| Category | Evidence still needed before cutover |
| --- | --- |
| Security and reliability | Verify remaining interruption paths beyond the tested agent response and live media timeouts. Validate delayed backend activity for each supported backend. Extend coverage to writers outside the shared lifecycle lock and interrupted external backup coordination. |
| Compatibility | Exercise the remaining legacy artifact, hardware drift, migration interruption and downgrade cases against recoverable real installations. |
| Networking | Complete the remaining backend-specific network cases. Cold IPv6 discovery on the tested Macvtap network requires explicit consent to propagate guest filters. Deployments that prohibit this permission lack a verified cold IPv6 path on this topology. |
| Regression | Complete outstanding drift and unsupported-topology cases with explicit outcomes. Keep current failures and lab limitations visible until their specific cases pass. |

## Fixes and evidence

The [independent review](independent-review/findings.md) identifies journal
validation, empty media, disk binding and restore serialization issues. Later
real-host work fixed packaging of the monitoring panel template (`32e7f76`)
and IPv6 multipath gateway verification (`85a25f5`). The registry test now sets
its intended permissions explicitly (`033ef80`).

### Repeating the checks

Use the production and lab-only worktrees separately. Run the offline suites
from each worktree. The injector at `tests/acceptance/interrupt_guest_ip.py`
accepts a boundary, a signal, a dedicated guest name and IP set options. After
each interruption record the journal, actual guest state, both XML views and
the mounted seed before choosing resume or rollback. The archive contains
the backend, clone/snapshot, space-exhaustion, migration-interruption and
packet-check scripts used in this lab. Addresses and identifiers in those
copies have been redacted.

The separate evidence archive contains redacted excerpts, selected XML fields,
guest observations, injection results and regression summaries. Its
`index.json` records both the raw source digest and the distributed excerpt
digest. Retain the failed attempts when interpreting subsequent passes.
The shipping cutover switch stays disabled and there is no v3.0.0 tag.
