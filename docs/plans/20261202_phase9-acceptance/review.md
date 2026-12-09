# Phase 9 independent review

This review records the Phase 9 state before the v3.0.0 release. The Phase 9
decision and host matrix are in [acceptance-report.md](acceptance-report.md).
The commit IDs below refer to the trees as reviewed, before the Git history
was rewritten.

Reviewed production tree: `bb41ead` on `feat/libvirt-native-management`.
Lab tree with the cutover gate enabled: `14155a8` on `lab/native-cutover`.
Review baseline: `0d75bc6`, then an ancestor of both reviewed trees.
At the time of review, the production gate `NATIVE_CUTOVER_ENABLED` was
false, the version string was `2.1.0`, and v3.0.0 had yet to be tagged.

This is a code and real-host review of the native-management branch. It is
not a production-ready declaration. Real-host checks ran on a remote Debian
12 KVM host. The management NIC was not bridged and was not given a test
address. Public addresses, lab keys, and guest passwords are not recorded
here. Large logs and disk images stay on that host.

## Result

No open critical or high finding remains in the fixes below. Several
declared features are still unverified on this host, so the Phase 9 release
criteria are not met. Do not enable the production cutover or tag `v3.0.0`
on this evidence alone.

## Findings

### F1. virt-install option injection

- Severity: high
- Status: fixed in `7775684` (lab `997aa7b`)
- Cause: virt-install 4.1.0 splits `--disk` and `--network` on commas. Disk
  bus, cache, discard, NIC model, bridge, and libvirt network names were
  copied into those arguments. A later `path=` could replace the prepared
  disk.
- Impact: a definition could point the new domain at a different disk file.
- Check: a dry-run `--print-xml` selected the injected path and defined no
  domain. Normalize tests cover the allow-lists. The same checks run again
  immediately before virt-install.
- Fix: allow only the documented disk and NIC tokens, and interface or
  network names that cannot contain a comma. Refuse a disk or seed path that
  contains a comma.

### F2. Unmanaged path use in delete, snapshot, restore, and bridge

- Severity: high
- Status: fixed in `bf1e3e7` (lab `ca5103a`)
- Cause: delete, snapshot rollback, and snapshot delete trusted path strings
  from state or snapshot JSON. A path that only started with a managed
  directory could remove or replace another VM's files. A custom image URL
  was cached under the URL basename. Bridge setup wrote interface names into
  shell lines. Legacy restore treated the VM name as a path.
- Impact: wrong disk, seed, state, or cache file could be deleted or
  replaced.
- Fix: those operations accept only that VM's canonical disk, seed,
  cloud-init directory, definition, and snapshot overlay, and they refuse
  symlinks. The image cache name is a hash of the URL. Bridge names must
  match a short allow-list. The restore name is one VM name, and only the
  matching system-disk and seed attributes are rewritten.

### F3. Legacy reinstall followed the native gate

- Severity: high
- Status: fixed in `997cff9` (lab `b58434f`)
- Cause: legacy reinstall undefines the domain before it records the result.
  `save_state` followed `NATIVE_CUTOVER_ENABLED`, so a failed native publish
  could run after the domain was already gone.
- Impact: an unmigrated VM could be left undefined with no new native record.
- Fix: `save_state` takes `publish_native`. Legacy reinstall passes false.
  Create and clone still follow the gate. Unmigrated VMs stay on effective
  YAML until `migrate activate`.

### F4. Forward filter match rejected by iptables 1.8.9

- Severity: medium
- Status: fixed in `cd0fad7` (lab `f2f08b4`)
- Cause: the filter rule used `--ctstatus DNAT`. Debian 12 iptables 1.8.9
  rejects that match. The command saved the forwarding file before the live
  rule failed.
- Impact: a failed change could leave a saved forward config without the
  intended filter rule.
- Check: `tests/test_forward_tool.py` (17 passed) asserts two `--ctstate`
  matches and no `--ctstatus`. On the lab host, a temporary TCP forward to a
  pinned NAT guest completed an external SSH handshake, and the rule and
  reservation were then removed.
- Fix: match `NEW,ESTABLISHED,RELATED` and a second `DNAT` state. If applying
  live rules fails, remove the partial chains and delete a config created by
  that command.
- Doc: `docs/forward-nat.md` matches the shipped rule. The historical plan
  spec now says the same.

### F5. Acceptance restore script crashed on a native set

- Severity: medium for the acceptance tool, not the product writer
- Status: fixed in `bb41ead` (lab `14155a8`)
- Cause: `tests/restore_recovery_point.py` read `points/N/config.json` before
  it looked for native management files. A sealed native set has no
  `config.json`.
- Impact: the legacy acceptance script raised `FileNotFoundError` instead of
  the intended refusal. It did not start a restore.
- Check: `tests/test_restore_recovery_point.py`, 11 passed on both trees. A
  real sealed set now exits with the native-set refusal, and the source VM
  stays running.
- Fix: detect the native bundle first. Require `config.json` only for a
  legacy point.

### F6. Restore preflight test scanned the live inventory

- Severity: test defect
- Status: fixed in `4d765c1` (lab `f1880c3`)
- Cause: the CLI chain test read the host provisioning and state directories.
  After a native VM existed, that scan refused legacy restore before the
  backup-chain check ran.
- Fix: the test uses empty directories. Refusal of a native inventory remains
  a separate test. The production check was not weakened.

## Real-host acceptance

These checks used the lab tree. The installed `/usr/local/sbin/kvm-vm` is the
production tree and keeps the gate off.

| Area | Result |
| --- | --- |
| Native migration of one running NAT VM | Passed. State v2, no effective YAML. |
| Native create | Passed. |
| Same-OS and cross-OS reinstall | Passed for Debian 12, Ubuntu 24.04, AlmaLinux 9, and Rocky Linux 9. Data disk and UUID kept. Instance ID changes, as cloud-init requires. |
| Native clone and concurrent delete | Passed. The copy had a new UUID, MAC, instance ID, and no backing file. One delete took the lifecycle lock; the other was refused. The source disk and SSH session stayed. |
| Maintenance and password reset | Passed. Policy is stored in provisioning. The new password was written to a mode `0600` file and was not printed. SSH key login still worked. |
| Backup and native restore | Passed with virtnbdbackup 2.55. A bad checksum was rejected. Restore left the VM shut off with autostart off, then boot kept the UUID, instance ID, and guest marker. |
| Legacy full restore, then native migration | Passed on a clean nested host with the gate off. Libvirt 9 rejected an itco watchdog added by libvirt 11. The acceptance script removed that watchdog only after that error and created the disk and cloud directories mode 0755. After an ACPI shutdown, prepare and activate published state v2 and kept the legacy backup. UUID and MAC stayed the same. Guest identity matched again after the next boot. Both test guests were then deleted. |
| Drift | Passed with zero mismatches. `--strict` exits 3 because each native seed ISO is `UNKNOWN`. |
| Forward, exporter, identity | Passed. A temporary TCP forward to a pinned NAT guest completed an SSH handshake, and the rule was removed. The exporter listened on `127.0.0.1` only. |
| Install and upgrade | Passed. v2.1.0 install, then two current installs, left provisioning, state, and definitions byte-for-byte unchanged. A custom prefix kept an administrator file. Provisioning mode was `0700`. |
| Bridge static IPv4 and IPv6 | Passed on an isolated bridge using documentation addresses `192.0.2.0/24` and `2001:db8:0:2::/64`. Changing IPv4 did not change the instance ID. Adding IPv6 kept IPv4 and link-local. Both addresses survived a reboot. A conflicting host address was refused and created no domain. |
| Debian 12 ifupdown and NetworkManager | Passed for a static IPv4 change on an isolated bridge. The image's own backend was netplan; a dry-run named it and did not change provisioning. A simple ifupdown file then reported `ifupdown` and verified the new address. One active NetworkManager Ethernet profile then reported `NetworkManager` and verified the next address. The instance ID and the `user-data` and `meta-data` hashes stayed the same. The test profile set IPv6 to disabled, so link-local was gone afterward. Debian's ifupdown plugin leaves a NIC unmanaged while it remains in `/etc/network/interfaces`; the stanza was moved aside before the profile could activate. The guest and bridge were deleted. NetworkManager was not installed on the host. |
| One family changed, the other kept | Passed on a later disposable Debian 12 guest with static IPv4 and static IPv6. Netplan kept the other family and link-local for a change in either direction. Both addresses survived an ACPI shutdown and start, and `check` reported `MATCH`. ifupdown kept the static IPv6 address and the same link-local during an IPv4 change. NetworkManager kept the static IPv6 address. Its link-local remained, with a different interface identifier. `--no-seed-update` left the seed hashes unchanged. `--config-only` did not change the running addresses. The guest and bridge were deleted. |
| DHCP transition and reinstall IP policy | Passed. On an isolated bridge, dnsmasq answered DHCP only on that bridge. Static to DHCP replaced the original address with a lease, and DHCP to static restored the requested address, gateway, and DNS entry. The instance ID and seed hashes stayed the same. A later guest kept a changed static address across native reinstall. Reinstall of a running guest requires `--force`. UUID and MAC stayed the same, and the new install received a new instance ID. The test guests were deleted. |
| Rejected guest IP apply | Passed. The cloud-init netplan file was immutable, so the guest write and its rollback both failed. The tool kept the staged seed and did not claim success. The running address, instance ID, provisioning file, and canonical seed hashes stayed unchanged. Deleting the guest removed the staged seed. |
| Failed live seed insert | Passed. The guest and provisioning already had the new address when the first live CD-ROM insert failed. The tool restored the original media and kept the staged seed. The canonical seed hashes and the instance ID stayed the same. The CD-ROM source was the original seed path again. Deleting the guest removed the staged seed. |
| Non-default route kept | Passed. One extra static route was present before an IPv4 change. The rewritten netplan file and the guest routing table still had that route, next to the new default route. The instance ID and the `user-data` and `meta-data` hashes stayed the same. The guest and bridge were deleted. |
| Provisioning save retried | Passed. The provisioning file was immutable, so the save failed after the guest already had the new address. The tool kept the staged seed and did not change the provisioning bytes or the canonical seed. Retrying the same command saved the new provisioning, updated the seed, and left the `user-data` and `meta-data` hashes unchanged. The guest and bridge were deleted. |
| IP change while a snapshot exists | Passed. One external snapshot was active, so the running disk was the overlay. `kvm-vm-ip set` exited 1 before printing a guest backend and reported that the owned disk could not be uniquely verified. The address, instance ID, provisioning file, and canonical seed hashes stayed unchanged. Snapshot delete kept the current guest data. The guest and bridge were deleted. |
| Configured DNS resolves | Passed. dnsmasq listened only on the isolated bridge. It answered one documentation name and refused another. The guest resolved the served name to the bridge address, both before and after the tool changed its address, and kept that address as its nameserver and default gateway. The instance ID and the `user-data` and `meta-data` hashes stayed the same. The DNS process, guest, and bridge were removed. |
| SLAAC kept across an IPv4 change | Passed. dnsmasq on the isolated bridge advertised `2001:db8:0:2::64`. radvd was not installed. The guest had no static IPv6 policy, learned one global address, and kept link-local. After the IPv4 change, the same global address, link-local address, and advertised default route were still present. The global address was briefly tentative, so the verified-address line listed only the new IPv4 address. Host IPv6 forwarding stayed off. The guest and bridge were deleted. |
| NAT DHCP reservation | Passed on a separate libvirt NAT network. The default NAT network was not changed. The gateway and an address outside the subnet were refused, and a dry-run did not change the network XML. Pinning the current lease kept SSH up and wrote a host entry for the guest MAC. Moving the reservation to another address in the DHCP range left the running lease until the guest renewed; the guest then used the reserved address. The reservation was still in the persistent XML after that network was stopped and started. The running guest lost its bridge port and was power-cycled by itself; it received the reserved address again. Unpin removed the host entry and did not reboot the guest. A later DHCP request could receive the same address because it remains inside the dynamic range. IPv6 reservations are not part of this tool. The guest and the test network were deleted. |
| Local static IP conflict | Passed for create on this host. Host-owned IPv4 and IPv6 addresses, including the management address and the default NAT gateway, were refused and created no domain. A shut-off native guest blocked its static IPv4 and IPv6 addresses. The same addresses on a second bridge passed dry-run. The running guest was still refused after its guest agent was stopped, and that refusal returned within one second. Changing the shut-off domain's bridge made the check follow the new bridge. Unreadable native provisioning failed closed and did not fall back to an effective YAML. A legacy state v1 definition on the same bridge was refused by the cutover create. A DHCP reservation on a disposable NAT network was refused, and an unreserved address passed dry-run. `--allow-ip-conflict` without `--no-start` was refused; with `--no-start`, dry-run warned and created nothing. The test guests, bridges, and disposable network were removed. The default NAT network and iptables ruleset were unchanged. The check does not probe the LAN. Macvtap parent changes were not part of this run. |
| Guest IP refusal before mutation | Passed on one disposable Debian 12 netplan guest. A libvirt backup checkpoint made `kvm-vm-ip set` exit before printing a guest backend. The provisioning file, seed hashes, instance ID, and running address stayed unchanged, and no seed staging directory was left. The checkpoint was deleted while the guest was running. An IPv6 literal supplied as IPv4, an address without a prefix, and the bridge address were refused. A persistent MAC that no longer matched the native binding stopped the tool before it could identify the primary NIC. Dry-run named netplan and changed nothing. Without `--yes`, and without a terminal, the command was cancelled. With the only netplan file moved aside, the guest reported an unsupported network configuration; the file was restored. `check` then matched the original address. The guest and bridge were removed. |
| Active disk job and interrupted IP change | An active block copy made `kvm-vm-ip set` stop before printing a guest backend and reported that a disk job was still running. Aborting the copy left the original disk in place. SIGINT during seed staging exited 130 before the guest write; canonical files stayed unchanged and the temporary directory was removed. SIGINT after the staged seed image existed also exited 130. The tool said the operation may have been partially applied and kept the staging directory. Provisioning and the canonical seed stayed on the old address, while the guest apply continued and the guest then used the new address. The lifecycle lock was released both times. This update is not atomic. The guest and bridge were removed. |
| NAT TCP and UDP forward | Passed on another separate NAT network. A listen address inside the NAT subnet was refused. Host port 22 was refused because the host already listens there, and two overlapping rules were refused. A dry-run wrote nothing. The applied TCP and UDP rules matched the host address outside the NAT subnet and one operator source. An outside TCP handshake reached guest SSH, and a UDP datagram was answered. Delete removed the config, both hook scripts, and the live rules, and the iptables ruleset matched the pre-test snapshot. The tool reported that libvirt reads the hook directory when the daemon starts. A later run restarted libvirtd once. QEMU process IDs did not change, and the management address stayed the same. The live rule remained, and SSH to the guest still worked. An ACPI shutdown removed the rule. Starting the guest put it back, the guest answered ping, and an outside TCP connection through the restored rule reached guest SSH. Changing the DHCP reservation while forwarding was enabled was refused. Stopping and starting that NAT network left the forward jumps first. Delete removed the rules, and the iptables ruleset matched the pre-test snapshot. The default NAT network was not changed. |
| Snapshot | Passed after upgrading this host from libvirt 9.0.0 to 11.3.0. QEMU stayed 7.2.22. Native create, rollback, and delete. Two disks are refused. Legacy state v1 create, rollback, delete, and offline create passed. Live delete after a later boot was refused without changing the recovery point. |
| Macvtap create and saved policy | Partial. A shut-off VM on the second, unplugged Ethernet port had one `direct` NIC in bridge mode. A dummy parent and a down parent were refused. `--config-only` changed the saved address and kept the instance ID. A later boot could not pass traffic: the port has no carrier, and a macvlan on it stays `LOWERLAYERDOWN`. |

## Limitations that remain

These do not reopen F1–F6. They do block a claim that every declared feature
was verified on this host.

- Snapshots are refused before any disk change when libvirt is older than
  9.9. This host was upgraded to 11.3.0 for the snapshot run. QEMU stayed 7.2.22.
  A backup started while a snapshot existed, and the next live delete needed
  a shutdown. Offline delete kept the current guest data.
- Debian 12's virtnbdbackup 1.9.15 does not write the checksum files that
  `kvm-vm backup check` requires. The lab used upstream 2.55, which does.
  The check was not weakened.
- Native drift reports seed ISO contents as `UNKNOWN`. That is not a match.
- `choose_os_variant` can still fall back to `generic` when osinfo has no
  short ID.
- Same-host native restore refuses an existing disk, cloud directory,
  provisioning file, state file, and migration stage. The operator must move
  those aside first. A later run restored the sealed set on a second
  libvirt in a nested KVM host instead of moving the live guest aside.
  Product native restore still defines the captured domain XML unchanged.
  A destination that cannot name a watchdog model, such as itco on libvirt 9,
  stops at define. The legacy acceptance script retries once without that
  watchdog; the product command does not.
  `virsh checkpoint-delete` also fails while the domain is shut off;
  `virsh undefine --checkpoints-metadata` removes the metadata without
  deleting backup files.
- `domifaddr` can list a stale DHCP lease before the address that answers.
- An isolated bridge has no apt route, so cloud-init cannot install
  `qemu-guest-agent` there. The IP tool then has no agent until the package
  is installed another way. A later run installed that package from
  downloaded files, without adding host NAT, and then changed the address
  through ifupdown and NetworkManager. A connected bridge is not affected
  by the missing route.
- Macvtap on this host was limited to a shut-off domain on an unplugged
  second port. Guest addresses, reboot persistence, and guest-agent updates
  were not observed. Do not attach that test to the management NIC.
- The host-audit warning was libvirt's runtime disk `index` on the live
  XML. Machine type and disk paths matched. `kvm-vm-check` ignores that
  index and still reports a real disk-path change.

## Offline regression

Do not add these runs together. Each line is one complete `pytest` selection
of `tests -m 'not e2e'`.

| Tree | Commit | Result |
| --- | --- | --- |
| Baseline, before later fixes | `0d75bc6` | 1269 passed, 14 skipped, 31 deselected |
| Tag `v2.1.0` | `67a590b` | 1142 passed, 4 skipped, 31 deselected |
| Both gates, before the forward fix | `4d765c1` / lab equivalent | 1300 passed, 4 skipped, 31 deselected |
| Both gates, forward fix | `cd0fad7` / `f2f08b4` | 1301 passed, 4 skipped, 31 deselected |
| Both gates, current trees | `bb41ead` / `14155a8` | 1303 passed, 4 skipped, 31 deselected |
| Both gates, disk-index fix | `ba11dc1` / `a7f7ab5` | 1304 passed, 4 skipped, 31 deselected |
| Both gates, legacy restore script | `ecb4878` / `cd109d3` | 1305 passed, 4 skipped, 31 deselected |

Four skips are optional host packages or a live bridge test that is off
unless `KVM_VM_BRIDGE_LIVE=1`. Thirty-one deselected tests are marked `e2e`
and need a real KVM guest. They were not turned into unit tests and their
assertions were not lowered.

## Release decision

This acceptance session is closed. Section 18 of the acceptance task is
not satisfied, so `v3.0.0` is not tagged:

- Snapshot create, rollback, and delete passed after this host moved from libvirt 9.0.0 to 11.3.0. QEMU stayed 7.2.22.
- Macvtap runtime traffic was skipped and is not verified. The only unused physical port has no carrier, and a macvlan on that port stays `LOWERLAYERDOWN`. The management NIC was not used.
- Host reboot checks were not run. An interrupted guest IP change can leave the guest on the new address while saved policy stays on the old one.
- The production gate stays off.

The supported snapshot range in `docs/snapshots.md` is unchanged. Passing
the 9.9 floor on another host would still need that host's own acceptance
record.
