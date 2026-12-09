# Phase 9.4 release acceptance

**Release decision: v3.0.0.** Native management is enabled by default. The release owner accepted the unresolved historical failure diagnosis and requested formal publication.
RHEL-family IP maintenance uses a reboot. The previous live preflight failed on all six tested AlmaLinux and Rocky Linux images. Cold IPv6 neighbor discovery failed with the default Macvtap receive filters.
Bidirectional IPv6 passed with explicit filter propagation on an isolated trusted guest. See the release conditions below for the outstanding historical failure diagnosis and lab coverage limits.

## Revisions and regression counts

The commit IDs for the original runs match the separately distributed evidence
and its release receipt. For source lookup in the rewritten Git history, use
the `v3.0.0` tag for the release and these corresponding commits for the fixes
discussed below.

| Change | Original commit | Rewritten commit |
| --- | --- | --- |
| Preserve the other static address during IP reactivation | `146dcc8` | `10a1f5b` |
| Retain the Ubuntu 26.04 guest interface name | `a0bb490` | `26f4cf7` |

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
| Reboot-only candidate, gate off | 1356 | 1 | 31 | 77.63 s |
| Reboot-only candidate, lab gate on | 1356 | 1 | 31 | 63.47 s |
| External-backup fix, gate off / lab gate on (independent runs) | 1358 each | 1 each | 31 each | 65.80 / 64.21 s |
| Dual-stack fix, gate off / lab gate on (independent runs) | 1359 each | 1 each | 31 each | 65.45 / 64.62 s |
| Ubuntu 26.04 fix, gate off / lab gate on (independent runs) | 1362 each | 1 each | 31 each | 63.45 / 63.53 s |

These are independent runs of `python3 -m pytest -q -m "not e2e"`. The opt-in
live bridge check was skipped and E2E cases were deselected. The two candidate
runs used umask 077. The opt-in bridge test separately passed on the nested KVM host in 0.21 seconds. The final tested product revision was `a0bb490e47190142467a2968d045f9e6f5bc7931`. The historical section identifies the three failing cases and the missing diagnostic evidence.

The reboot-only candidate was `116841432501df8c00331d00f96040716ef97b99`. The dual-stack verifier was `146dcc8f84df4e16711245260d17134cd2c32732`. Its native lab copy changed only the cutover constant. The regression rerun used checkout-equivalent file modes. An earlier test archive had group-writable example templates, and all nineteen template validation tests correctly rejected them.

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
| Seed and provisioning | Real-host verified for selected cases | Guest-visible ISO contents checked. One real post-eject failure reproduced and recovered using the original journal. Immutable provisioning induced a write error. A full 1 MiB tmpfs in a private mount namespace produced real ENOSPC during config-only/no-seed publication. The original policy digest survived and rollback succeeded after space was freed. In a separate live case the agent was stopped inside the guest. Recovery refused, preserved the journal byte-for-byte and succeeded after the agent restarted. See `enospc/` and `agent-offline/`. A second publication with over 12 KiB of policy data and 4 KiB available failed safely with the prior digest intact. The later strace run in `closure/write/` captured a short write. A connected QGA process held in a stopped state timed out after 10 seconds. Recovery preserved the journal digest and succeeded after the agent resumed. Stopping the real virsh eject and insert clients in separate runs triggered their 20-second timeouts. Each rollback succeeded. The final guest-mounted ISO matched all three host cloud-init inputs. See `agent-timeout/` and `media-timeout/`. |
| Debian 12, Debian 13, Ubuntu 24.04 | Real-host verified for selected netplan paths | IPv4/IPv6 addressing, seed and recovery observed. Debian 12 and Ubuntu exercised dual-stack static/DHCP transitions and post-reboot checks. Multipath gateway verification required a code fix. See the later three-backend checks for RA, DNS, DAD and drift. |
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

## Additional real-host acceptance

| Test | Observation | Evidence directory |
| --- | --- | --- |
| Real short write, ENOSPC and recovery | strace recorded a write of 8,235 bytes returning 4,096. The next write failed with ENOSPC. The prior policy digest survived and journal rollback completed. | `closure/write/` |
| Kill before and after canonical seed rename | A separate SIGKILL on either side of the actual rename left a recoverable journal. Both rollbacks restored the prior policy and all three seed input digests. The private mount namespace contained copies of management files for the verified, shut-off domain. | `closure/seed/` |
| External libvirt work after IP preflight | An external persistent MAC change refused publication and rollback worked after restoring the XML. On the earlier code, a real pull backup that started after staging allowed config-only IP publication. With `5c04ca7` the same backup caused refusal, preserved the policy and kept a recoverable journal. Aborting the backup allowed rollback. Operators still need to coordinate outside writers throughout backup capture. | `closure/external/` |
| First delivery of an old request after rollback | A real QGA process waited outside the guest lock. Before rollback its token had never been claimed. Rollback published a mode-0600 fence, then releasing that original process produced a token refusal. A separate guest reboot changed the boot ID with a pending journal. The journal bytes and fence survived and replay after rollback could not restore the superseded address. | `closure/fence/` |
| Netplan, ifupdown and NetworkManager | Three dedicated Debian 12 guests used the actual backends. Each booted static dual stack and resolved both DNS test records. Default routes, link-local addresses and DAD completion were checked. After real backend activation, delaying the reply kept the guest lock held. Recovery refused until the apply finished, then rolled back and rejected replay. Each backend also obtained addresses matching both DHCP server leases. NetworkManager initially showed a transient IPv6 mismatch following IPv4 rollback. Fix `146dcc8` waits for an unchanged, previously matching managed static address and passed the same test. | `closure/backend/` |
| Router advertisements and duplicate addresses | On an isolated two-prefix network, each backend obtained a SLAAC address, a stateful DHCPv6 address and a link-local address. A peer in a separate network namespace already held the deliberately duplicated address. Linux marked it `dadfailed`, and the product excluded it from usable-address observations on all three guests. | `closure/ra/` |
| Asynchronous work after guest lock release | In distinct runs, suspended the actual NetworkManager or systemd-networkd service, or dropped DHCPv4 replies on the ifupdown guest’s tap. The original guest worker exited and the lock was demonstrably available before lifting the fault. After rollback, checks at 0, 10 and 45 seconds confirmed the original IPv4 without a late overwrite. | `closure/backend/` |
| Migration and downgrade | A read-only publication directory, SIGKILL after durable v2 publication, and an external YAML edit during activation each reached ACTIVE after the documented reviewed recovery. The staged prior state and definition remained byte-identical. A mixed restore destination refused legacy restore. A fresh legacy-only nested host restored the pre-upgrade backup and verified marker, guest identity, SSH, state v1, and the actual v2.1.0 CLI's validate and status commands. | `closure/migration/`, `closure/downgrade/` |
| Remaining native backup points | Independently restored points 0 and 2 in the nested destination with the source fenced. Each booted, accepted SSH and matched the chosen point's captured guest data, identity and configuration. Together with the previous point 1 run, all three points of this set were boot-verified. | `closure/restore/` |
| Snapshot and backup interoperability | The product refused snapshot and lifecycle mutations against active backup work or tracking. Snapshot rollback and deletion preserved their respective markers. Both points in the new post-snapshot chain were booted on the isolated destination and matched their captured guest data, UUID, CPU and memory. A new full backup from that restored guest passed stream verification. Guest data was checked over QGA on the destination. | `closure/interop/` |
| Drift and topology | With real libvirt and isolated management files, incorrect UUID, primary MAC, instance ID and network-config each yielded exit 1 on the corresponding field. Restoring the inputs yielded exit 0 and file digests stayed unchanged during observation. Removing the seed attachment produced a mismatch. With an unresolved offline disk backing chain, strict mode returned 3 and IP mutation refused. With two NICs the IP tool refused before creating a journal. Persistent XML matched after each XML experiment. A separate live test reported a persistent-only memory edit as informational DIFFERENT (exit 0). A guest IPv4 prefix-only edit produced MISMATCH; restoring it returned exit 0. Static host audit returned JSON with exit 0. | `closure/drift/` |

### Reinstall across the catalog

A Debian 12 guest was reinstalled across nine distinct destinations covering AlmaLinux and Rocky Linux 8, 9 and 10, Debian 13, and Ubuntu 24.04 and 26.04. The checks included guest OS, fresh cloud-init identity, SSH, stable domain UUID, hardware and the attached data disk. Rocky Linux 10 and Ubuntu 26.04 required an updated osinfo database. The stock database refused the unknown IDs. The lab used an isolated upstream database at `12ea1923a73383595af76904e4ae864d3e4d8ba4`. Ubuntu 26.04 initially reached SSH with degraded cloud-init after a failed interface rename. With the MAC-matched seed from `a0bb490`, a fresh Rocky Linux 9 to Ubuntu 26.04 reinstall completed cloud-init successfully. The IP tool then set static dual stack. SSH with the same pinned host key confirmed both guest addresses, and the tool restored DHCP before shutdown. See `closure/reinstall/` and `closure/osinfo/`.

### Historical incomplete run

With the original revision `412ccb5251abc72b71a41649b391631b30401125`, the recorded progress symbols place the failures at selected items 144–146. Collecting the original selection in order maps them to `test_full_lifecycle_hooks_drift_and_rebuild`, `test_file_input_live_ip_warning_orphan_and_hook_safety` and `test_static_ip_matrix_shifted_range_and_edge_cases` in `tests/test_forward_tool.py`. The two earlier skip positions also align with the bridge opt-in check and sshd parser case. All three selected cases passed in a separate local rerun. The complete historical revision on the KVM host passed 1,329 with one skip and 31 deselections. Using the same local selection and 190-second limit with normal host permissions yielded 1,294 passed, 16 skipped, 31 deselected in 64.05 seconds. A restricted local attempt had six different failures involving socket and ownership operations. The three mapped forwarding cases passed there as well. The stored original output contains neither the failing assertions nor the subprocess errors. Successful reruns do not establish the original root cause.

## Open release conditions

| Category | Current decision |
| --- | --- |
| Historical regression | The three original failures have been mapped to tests, but the original assertions or tracebacks have not been recovered. Repeated passes and unrelated failures in a restricted rerun cannot establish their cause. The release owner explicitly closed further investigation and accepted this exception for v3.0.0. |
| Reliability and compatibility scope | Real failures, interrupted recovery, external backup coordination, first-use and replayed stale tokens, migration interruption, legacy downgrade from a sealed recovery point, and all tested restore points now have evidence. External tools still require operator coordination, and restoring a prior point discards later guest changes unless independently preserved. Arbitrary undocumented legacy layouts and all possible external writer timings have no blanket guarantee. |
| Networking scope | RHEL-family managed updates use reboot. Default Macvtap filters failed cold IPv6 discovery on the tested topology. Explicit per-guest consent passed. The real backend, DHCP, DNS, RA and duplicate-address evidence above is scoped to the listed systems and configurations. |
| Publication | On the remote KVM host a fresh Debian 12 VM created by the shipping binary had state v2 and a matching domain UUID. The guest responded through QGA, migration status reported ACTIVE with verified network identity, and clean shutdown completed. The formal release enables native creation and migration activation. Its offline suite passed 1,362 tests in 61.52 seconds, with one optional test skipped and 31 E2E tests deselected. |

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
See the formal release receipt for the tagged revision and archive verification.
