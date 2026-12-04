# Phase 9 final acceptance report

This report records the Phase 9 review and the remote-host run. It does
not declare production readiness. Public addresses, lab keys, guest
passwords, and disk images are not included.

## Recommendation

This acceptance session is closed. Do not enable the production cutover.
Do not tag `v3.0.0`. The version stays `2.1.0`.

The security findings from this review are fixed, and both gate settings
pass the offline suite. Snapshot create, rollback, and delete passed after
this host's libvirt was upgraded from 9.0.0 to 11.3.0. QEMU stayed 7.2.22
and the existing guests were not restarted.

These items are still open, so section 18 is not met:

- Macvtap runtime traffic was skipped at the operator's request. The unused
  physical port has no carrier, and a macvlan on it stays `LOWERLAYERDOWN`.
  The management NIC was not used. This is not a passed result.
- Host reboot checks were not run. They were held so they could be done
  once, together, only after an explicit go-ahead. That set is forward-rule
  persistence across a host reboot, and the safe host reboot in section 15.
  Restarting `libvirtd` was done and is not a host reboot.
- Guest IP on this host did not cover every declared row. IPv6 static and
  DHCPv6 transitions were not run. Ubuntu netplan and AlmaLinux or Rocky
  NetworkManager were not run as their own images. A changed Macvtap parent
  was not checked. An IP change interrupted by SIGINT is not atomic: the
  guest can reach the new address while provisioning and the canonical seed
  stay on the old one.

## Documents

| Topic | Where it lives |
| --- | --- |
| Architecture and ownership | [ADR 0008](../../adr/0008-libvirt-native-management.md) |
| Definition fields | [configuration.md](../../configuration.md) |
| Commands | [commands.md](../../commands.md) |
| Migration, reinstall, backup, restore | [full-backup-restore.md](../../full-backup-restore.md), [snapshots.md](../../snapshots.md) |
| Companion tools | [guest-ip.md](../../guest-ip.md), [nat-ip.md](../../nat-ip.md), [forward-nat.md](../../forward-nat.md), [bridge-host.md](../../bridge-host.md) |
| Drift | [kvm-vm-check.md](../../kvm-vm-check.md) |
| Monitoring | [monitoring.md](../../monitoring.md) |
| Review findings | [review.md](review.md) |
| Release notes | [release-notes.md](release-notes.md) |

## Environment

Remote Debian 12 host, used only for acceptance. QEMU 7.2.22. libvirt
started at 9.0.0 and was upgraded to 11.3.0 from bookworm-backports for
the snapshot run; the running QEMU processes were not replaced.
virt-install 4.1.0, iptables 1.8.9 (nf_tables), Python 3.11. Management
connectivity stays on its original NIC. That NIC was not bridged. The
second physical port was brought up only long enough to see that it had
no carrier, then set down again. Libvirt's `default` NAT network was used
for the long-lived guests. virtnbdbackup 2.55 was installed for the backup
checks because the distro 1.9.15 package does not write checksum files.

Two guests remained at the end of the run: one migrated Debian NAT VM and
one native VM whose last reinstall is Rocky Linux 9. Test bridge and
macvtap guests were deleted.

## OS and network matrix

| Guest | Operation | Network | Result |
| --- | --- | --- | --- |
| Debian 12 | Migrate, backup, restore, clone, maintenance, password reset | libvirt NAT | Passed |
| Debian 12 | Native create, then reinstall | libvirt NAT | Passed |
| Ubuntu 24.04 | Cross-OS reinstall | libvirt NAT, hardware kept | Passed |
| AlmaLinux 9 | Cross-OS reinstall | libvirt NAT, hardware kept | Passed |
| Rocky Linux 9 | Cross-OS reinstall | libvirt NAT, hardware kept | Passed |
| Debian 12 | Static IPv4, then add IPv6, reboot | Isolated bridge, netplan | Passed |
| Debian 12 | Macvtap create and config-only address change | Unplugged second port, guest shut off | Partial |
| Debian 12 | ifupdown, then NetworkManager, static IPv4 | Isolated bridge | Passed |
| Debian 12 | Change one address family, then shut down and start | Isolated bridge, netplan, ifupdown, NetworkManager | Passed |
| Debian 12 | Static to DHCP, then DHCP to static | Isolated bridge, dnsmasq on that bridge only | Passed |
| Debian 12 | Reinstall after an IP policy change | Isolated bridge, netplan | Passed |
| Debian 12 | Rejected guest IP apply | Isolated bridge, immutable netplan file | Passed |
| Debian 12 | Failed live seed insert | Isolated bridge, netplan | Passed |
| Debian 12 | Non-default route kept across an IPv4 change | Isolated bridge, netplan | Passed |
| Debian 12 | Provisioning save failed, then the same change was retried | Isolated bridge, netplan | Passed |
| Debian 12 | IP change while a snapshot exists | Isolated bridge, external snapshot | Passed |
| Debian 12 | DNS written by the tool resolves on the guest | Isolated bridge, dnsmasq on that bridge only | Passed |
| Debian 12 | SLAAC kept across an IPv4 change | Isolated bridge, router advertisements from dnsmasq | Passed |
| Debian 12 | NAT DHCP pin, move, network restart, unpin | Separate libvirt NAT, not the default network | Passed |
| Debian 12 | NAT TCP and UDP forward | Separate libvirt NAT, source-limited | Passed |

The Debian 12 image on that bridge started on netplan. A dry-run named
that backend and did not change provisioning. The same disposable guest
was then given a simple ifupdown file and, after that, one NetworkManager
Ethernet profile. Each live change reported its backend, verified the new
static address, kept the instance ID, and left the `user-data` and
`meta-data` hashes unchanged. The NetworkManager profile used for this
run set IPv6 to disabled, so the link-local address was not kept.
Debian's NetworkManager ifupdown plugin also leaves a NIC unmanaged while
`/etc/network/interfaces` still names it; that stanza was moved aside
before the profile could activate. The guest and the bridge were then
deleted. NetworkManager was not installed on the host.

A later disposable guest started with static IPv4 and static IPv6 on
netplan. A dry-run did not change the guest or provisioning. Changing
IPv4 kept the static IPv6 address and link-local. Changing IPv6 kept the
static IPv4 address and link-local. An ACPI shutdown and start kept both
addresses, the instance ID, and the `user-data` and `meta-data` hashes.
`check` reported both families `MATCH`. The same guest was then moved to
ifupdown with both families configured. An IPv4 change kept the static
IPv6 address and the same link-local. One NetworkManager profile with
both families then accepted an IPv4 change and kept the static IPv6
address. Link-local remained, but its interface identifier was no longer
the original EUI-64 address. While IPv6 duplicate-address detection was
still tentative, the tool's verified-address line listed only the new
IPv4 address. `--no-seed-update` changed the running IPv4 address and left
the seed hashes unchanged. `--config-only` updated the saved address and
seed without changing the running addresses. The guest and bridge were
deleted. NetworkManager was not installed on the host.

Another disposable guest moved from static IPv4 to DHCP and back. DHCP
was served only by a dnsmasq bound to that bridge. The lease replaced the
original static address. Returning to static restored the requested
address, gateway, and DNS entry. The instance ID and the `user-data` and
`meta-data` hashes stayed the same. A later guest was created with one
static address, then the tool saved a different one. Native reinstall of
the running guest requires `--force`. After that reinstall the guest
booted with the updated address, not the address from create. The UUID
and MAC stayed the same, and cloud-init issued a new instance ID. The
guest, bridge, and DHCP process were removed.

A later disposable guest had its cloud-init netplan file made immutable.
The tool reported netplan and the current address, then failed because it
could not replace that file. Rollback of the guest file also failed. The
tool kept the staged seed directory and said the operation might be
partially applied. The running address stayed the original static address.
The instance ID, the provisioning file, and the canonical `user-data`,
`meta-data`, and `network-config` hashes did not change. Deleting the
guest removed the staged seed. The bridge was removed. NetworkManager was
not installed on the host.

The next disposable guest accepted a new static address in the guest and
in provisioning. The first live CD-ROM insert was then forced to fail.
The tool reported that the original media was restored and that the guest
and YAML might already have been updated. The canonical seed hashes were
unchanged, and the CD-ROM source was the original seed path again. The
instance ID stayed the same. The staged seed directory remained until the
guest was deleted. The bridge was removed.

A later disposable guest had one extra static route that was not the
default route. Changing the managed IPv4 address left that route in the
rewritten netplan file and in the guest routing table, next to the new
default route. The tool verified the new address. The instance ID and the
`user-data` and `meta-data` hashes stayed the same. The guest and bridge
were deleted.

A later disposable guest had its provisioning file made immutable after
the guest was already running. The IP tool changed the guest address,
then failed while replacing that file. It reported that the operation
might be partially applied and kept the staged seed. The provisioning
bytes and the canonical seed hashes were still the original ones, while
the guest was already using the new address. The same command was then
retried with the file writable. It saved the new provisioning, updated
the seed, and left the `user-data` and `meta-data` hashes and the
instance ID unchanged. The guest and bridge were deleted.

A later disposable guest had one kvm-vm external snapshot. `kvm-vm-ip set`
exited 1 before it printed a guest backend. The active disk was the
snapshot overlay, so the ownership check reported that the owned disk
could not be uniquely verified. The running address, instance ID,
provisioning file, and canonical seed hashes stayed unchanged. Snapshot
delete kept the current guest data, and the guest and bridge were then
deleted.

A later disposable guest used a DNS server bound only to that bridge.
The server answered one documentation name and did not answer another.
Before and after the tool changed the address, the guest resolved the
served name to the bridge address, failed the other name, kept
`192.0.2.1` as its nameserver, and kept the default route through that
address. The instance ID and the `user-data` and `meta-data` hashes
stayed the same. The DNS process, guest, and bridge were removed. The
tool's own verify still checks the address and default route, not DNS.

The same bridge then advertised the documentation prefix
`2001:db8:0:2::/64`. dnsmasq sent the advertisements. radvd was not
installed. The guest had no static IPv6 policy. It learned one global
address from the advertisement and kept its link-local address. After
the tool changed the IPv4 address, that same global address and
link-local address were still present, and the default IPv6 route still
came from the advertisement. The new address was briefly tentative
while duplicate-address detection ran, so the tool's verified-address
line listed only the new IPv4 address. The instance ID and the
`user-data` and `meta-data` hashes stayed the same. Host IPv6
forwarding was off before and after. The guest, bridge, and
advertisement process were removed.

A disposable Debian 12 guest used DHCP on a separate libvirt NAT network.
The host's default NAT network was not changed. The tool refused the
network gateway and an address outside the subnet, and a dry-run added no
reservation. Pinning the current lease kept SSH up and wrote a host entry
for the guest MAC. Moving that reservation to another address inside the
DHCP range left the running lease in place until the guest renewed DHCP;
the guest then used the reserved address. Stopping and starting that NAT
network left the reservation in the persistent XML. The running guest lost
its bridge port, so it was power-cycled by itself. It received the reserved
address again, and SSH worked. Unpin removed the host entry and did not
reboot the guest. After another guest power cycle the same address could
be leased dynamically, because it still sits in the DHCP range, and the
host entry stayed absent. The tool does not manage IPv6 reservations.
The guest and the test network were deleted. The default NAT network and
the two long-running guests were unchanged.

Another disposable guest on a new NAT network was pinned, then given one
TCP forward and one UDP forward. The tool refused a listen address inside
the NAT subnet, refused host port 22 because the host already listens
there, and refused two overlapping rules. A dry-run wrote no file. The
applied rules matched the host address outside that subnet and one
operator source. From outside the host, TCP reached the guest SSH port
and a UDP datagram came back. Deleting the forward removed the config,
both hook scripts, and the live rules. The iptables ruleset then matched
the pre-test snapshot. The tool also said libvirt reads the hook directory
when the daemon starts. A later run restarted libvirtd once. The QEMU
process IDs did not change, and the management address stayed the same.
The live forward rule was still present, and SSH to the guest still
worked. An ACPI shutdown removed the rule. Starting the guest put the
rule back. The guest answered ping and SSH, and an outside TCP
connection through the restored rule reached guest SSH. Changing the
DHCP reservation while that forward was enabled was refused. Stopping
and starting that NAT network left the forward jumps first in
PREROUTING and FORWARD. Delete then removed the config, both hook
scripts, and the live rules. The iptables ruleset matched the snapshot
taken before the test. The guest and the test network were deleted.
The default NAT network was not changed.

`domifaddr` can list a stale DHCP lease first. The address that answers
SSH is the one to trust.

Local static IP checks were exercised on an isolated bridge with
documentation addresses, plus one disposable NAT network. Create refused
the bridge's own IPv4 and IPv6 addresses, the host management address,
and the default NAT gateway, and it created no domain. A shut-off native
guest blocked the same IPv4 and IPv6 addresses. The same addresses on a
second bridge passed dry-run and created nothing. After the guest was
running, the IPv4 address was still refused. Stopping its guest agent
did not hide that provisioning claim, and the refusal returned within
one second. Changing the shut-off domain's bridge in libvirt made the
old bridge accept a dry-run and made the new bridge refuse the address.
Unreadable native provisioning failed closed with no new domain, and it
did not fall back to an effective YAML. After that file was restored, a
fresh address passed dry-run. A legacy state v1 guest on the same bridge
made the cutover create refuse that address from the legacy definition.
A DHCP reservation on the disposable NAT network was refused, and an
unreserved address there passed dry-run. `--allow-ip-conflict` without
`--no-start` was refused. With both flags, dry-run warned and created
nothing. The test guests, both bridges, and the disposable NAT network
were removed. The default NAT network and the iptables ruleset were
unchanged. This check does not probe the LAN. Macvtap parent changes
were not part of this run.

A later disposable Debian 12 guest on that same kind of bridge had one
libvirt backup checkpoint. `kvm-vm-ip set` exited before printing a
guest backend and reported the checkpoint. The provisioning file, seed
hashes, instance ID, and running address stayed unchanged, and no seed
staging directory was left. The checkpoint was then deleted while the
guest was still running. An IPv6 literal supplied as IPv4, an address
without a prefix, and the bridge's own address were refused. Changing
the persistent domain MAC away from the native binding stopped the tool
before it could identify the primary NIC. A dry-run named netplan and
did not change the guest. Without `--yes`, and without a terminal, the
command was cancelled. Moving the only netplan file aside made the
guest report an unsupported network configuration; the file was put
back. After these refusals, `check` still matched the original address.
The guest and bridge were removed.

A later disposable guest had an active block copy. `kvm-vm-ip set`
exited before printing a guest backend and reported that a disk job
was still running. The provisioning file, seed, instance ID, and
running address stayed unchanged. Aborting the copy left the original
disk in place. SIGINT during seed staging exited 130 before the guest
write. The canonical files stayed unchanged, the temporary directory
was removed, and the lifecycle lock was released. SIGINT after the
staged seed image existed also exited 130. The tool said the operation
may have been partially applied and kept the staging directory.
Provisioning and the canonical seed stayed on the old address. The
guest apply continued, and the guest then used the new address. The
lifecycle lock was released. This update is not atomic. The guest and
bridge were removed.

## Failure recovery and concurrency

- A corrupted virtnbdbackup checksum is rejected. The good sealed set still
  verifies.
- Copies of that set are also refused: a missing data checksum, a changed
  sealed checksum, a management bundle whose own digest no longer matches,
  and a backup domain UUID that does not match the management bundle.
  The original set still verifies, and no domain was created.
- A copy whose file timestamps were not preserved was refused before any
  disk write. The same set copied with timestamps kept passed checksums,
  restored onto a second libvirt, and was booted there. See the backup
  row below.
- Legacy acceptance restore refuses a native set instead of raising
  `FileNotFoundError`.
- Creating a VM on a host-owned address, or on a static address already
  claimed by a shut-off native guest, a running native guest, a legacy
  definition, or a NAT reservation, is refused before a domain exists.
  Unreadable native provisioning fails closed instead of using an old
  effective YAML.
- A backup checkpoint makes `kvm-vm-ip set` stop before it changes the
  guest. An address of the wrong family, a missing prefix, a host-owned
  address, a persistent MAC that no longer matches the native binding,
  cancellation, and an unsupported guest network file also leave the
  provisioning, seed, and running address unchanged.
- An active block copy makes `kvm-vm-ip set` stop before the guest
  change. SIGINT during seed staging stops before the guest write.
  SIGINT during the guest apply can leave the guest on the new address
  while provisioning and the canonical seed stay on the old one. The
  lifecycle lock is released. The update is not atomic.
- Corrupt provisioning makes drift exit 2. It does not fall back to an
  old effective YAML.
- Two deletes of the same clone: one holds the lifecycle lock and deletes
  only that clone; the other is refused. The source disk and SSH session
  stay.
- Two snapshot creates of one shut-off VM: one creates the snapshot, and
  the other is refused because it does not hold the lifecycle lock. The
  snapshot is then deleted.
- `SIGKILL` during snapshot create leaves the lifecycle lock and an empty
  record directory. The disk stays the original image, and libvirt has no
  snapshot. After the dead process is confirmed, removing that lock lets
  `snapshot delete` remove the record.
- `SIGINT` after the snapshot record appears, and before libvirt creates
  the snapshot, stops that create. The record stays `creating`, the disk
  stays the base image, and `snapshot delete` removes the record.
- `SIGTERM` to a read-only `monitor` process exits 143 and leaves the
  guests running.
- A full backup started while a native snapshot existed. Snapshot delete
  refused while that checkpoint remained, and the snapshot was unchanged.
  After the checkpoint was retired, live delete failed with a QEMU
  permission error. Shutdown and delete kept the guest files written after
  the snapshot. A new full backup then passed `kvm-vm backup check`, and
  its checkpoint was retired.
- A forward that cannot be applied rolls the saved config back. The live
  successful forward was removed after the handshake check.
- An immutable guest netplan file made `kvm-vm-ip set` fail before the
  guest address changed. The tool reported that rollback failed and kept
  the staged seed. Provisioning and the canonical seed files stayed at
  the original address. Deleting that guest removed the staged seed.
- The first live seed insert was forced to fail after the guest and
  provisioning already had the new address. The tool restored the original
  CD-ROM. The canonical seed hashes and the instance ID stayed the same.
- An immutable provisioning file made the save fail after the guest
  address had already changed. The same command, retried after the file
  was writable, saved the new provisioning and updated the seed. The
  `user-data` and `meta-data` hashes stayed the same.
- `kvm-vm-ip set` refused a guest that had an external snapshot before
  it changed the address. The active disk was the overlay, so the owned
  disk could not be verified. Provisioning and the canonical seed stayed
  unchanged. Snapshot delete then kept the current guest data.
- While a lifecycle lock was held, snapshot create, native restore,
  migration prepare, clone, reinstall, delete, maintenance, and password
  reset were refused. `kvm-vm-nat-ip pin`, `kvm-vm-forward set`, and
  `kvm-vm-ip set` were refused as well, including the installed copies.
  No password file was written. Network XML, state, provisioning, and the
  domain list were unchanged, and the lock was removed afterward.
- The host audit warning came from libvirt's runtime disk `index`.
  Machine type and disk paths already matched. The checker now ignores
  that index. Both running guests then match their inactive XML, and a
  changed disk path still counts as drift.
- A legacy full backup of a disposable state v1 guest restored on a clean
  nested host. Its provisioning directory was empty and its kvm-vm gate was
  off. Identity, vCPU, memory, and guest data matched. Libvirt 11 had added
  an itco watchdog that the destination's libvirt 9 refused to define. The
  acceptance script removed that watchdog only after the define error named
  an unknown model, and it created the disk and cloud directories mode 0755
  so the QEMU user could traverse them. Boot to SSH took 35.4 s. The source
  guest and the nested host were deleted afterward. That restored guest was
  not migrated to native.
- A later disposable state v1 guest was restored the same way on a new clean
  nested host, then shut down with ACPI. `migrate prepare` staged it.
  `migrate activate`, using the gate-on binary, published native provisioning
  and state v2 and kept the legacy backup. UUID and MAC stayed the same.
  After the next boot on that host's own NAT, guest identity still matched.
  Restore took 15.3 s and boot to SSH took 35.6 s. The source guest and the
  nested host were deleted. The two long-running guests were unchanged.

Host reboot was not part of this run. Synchronous libvirt hooks still do
not take the lifecycle lock.

## Offline regression

Each line is one `python3 -m pytest -q tests -m 'not e2e'` run. Do not add
the rows together.

| Commit | Gate | Result |
| --- | --- | --- |
| `0d75bc6` | off | 1269 passed, 14 skipped, 31 deselected |
| `67a590b` (`v2.1.0`) | off | 1142 passed, 4 skipped, 31 deselected |
| `cd0fad7` / lab `f2f08b4` | off and on | 1301 passed, 4 skipped, 31 deselected |
| `bb41ead` / lab `14155a8` | off and on | 1303 passed, 4 skipped, 31 deselected |
| `ba11dc1` / lab `a7f7ab5` | off and on | 1304 passed, 4 skipped, 31 deselected |
| `ecb4878` / lab `cd109d3` | off and on | 1305 passed, 4 skipped, 31 deselected |

`ba11dc1` is the checker fix above. `ecb4878` is the legacy restore script
fix: an unknown watchdog is dropped only after the destination rejects it,
and the restored directories are mode 0755. Four skips are
optional packages or the live bridge drill. Thirty-one deselected tests
are marked `e2e`.

## Release gate

| Criterion | Status |
| --- | --- |
| Independent review | Done. See [review.md](review.md). No open critical or high finding. |
| Offline suite, gate off and on | Passed at `ecb4878` / `cd109d3`: 1305 passed, 4 skipped, 31 deselected. |
| Migration, native lifecycle, reinstall | Passed on the lab host. |
| Cross-OS reinstall of the four exercised families | Passed. |
| Companion tools and drift | Passed, with seed ISO contents left `UNKNOWN`. Debian 12 ifupdown and NetworkManager each accepted one static IPv4 change on an isolated bridge. A later guest kept the other address family when one family changed, including after an ACPI shutdown and start. Static and DHCP transitions passed, and native reinstall kept the updated address. An immutable netplan file made the guest apply fail without changing the running address, provisioning, or canonical seed. A failed live seed insert restored the original CD-ROM and left the canonical seed unchanged while the guest and provisioning already had the new address. A non-default static route stayed in netplan and in the guest routing table when the managed IPv4 address changed. An immutable provisioning file made the save fail after the guest address had changed; retrying the same command then saved the new provisioning and updated the seed. An external snapshot made `kvm-vm-ip set` stop before changing the address, because the overlay was the active disk. A DNS server bound only to the isolated bridge answered one name for the guest before and after an address change. Router advertisements on that bridge gave the guest a global address, and that address plus link-local survived an IPv4 change. A DHCP reservation on a separate libvirt NAT network was pinned, moved, kept across a stop and start of that network, and removed. IPv6 reservations are not part of this tool. A source-limited TCP and UDP forward on another disposable NAT guest worked from outside the host, and delete removed the rules and hook files. Restarting libvirtd once left QEMU process IDs and the management address unchanged, and SSH to the guest still worked. An ACPI shutdown removed the live rule. Starting the guest put it back, and an outside TCP connection through that rule reached the guest. Changing the DHCP reservation while forwarding was enabled was refused. Stopping and starting that NAT network left the forward jumps first. Local static IP checks refused host-owned addresses, a shut-off native guest, a running native guest with its guest agent stopped, a legacy definition, and a NAT reservation. The same address on another bridge passed dry-run. Changing the domain bridge in libvirt followed the new bridge. Unreadable native provisioning failed closed. `--allow-ip-conflict` requires `--no-start`. The check does not probe the LAN. Macvtap parent changes were not part of this run. A backup checkpoint made `kvm-vm-ip set` stop before printing a guest backend. A wrong address family, a missing prefix, the bridge address, a persistent MAC that no longer matched the native binding, cancellation, and a missing netplan file also left provisioning, the seed, and the running address unchanged. Dry-run named netplan and changed nothing. `check` still matched the original address. An active block copy made `kvm-vm-ip set` stop before printing a guest backend. SIGINT during seed staging exited 130 before the guest write. SIGINT after the staged seed image existed also exited 130, left provisioning and the canonical seed on the old address, kept the staging directory, and the guest then used the new address. The lifecycle lock was released. This update is not atomic. |
| Snapshot | Passed on libvirt 11.3.0 and QEMU 7.2.22. Native single-disk create, rollback, and delete. Two disks are refused. Legacy state v1 create, rollback, delete, and an offline snapshot also passed. A live delete after that offline snapshot was refused and left the recovery point unchanged; shutdown and delete then kept the new guest file. Migration prepare was blocked while the snapshot existed. |
| Backup and native restore | Passed with virtnbdbackup 2.55. Full and incremental checks both passed. The incremental stream was applied, and the earlier full point was reconstructed on its own; `qemu-img check` found no errors. The same sealed point was then restored on a second libvirt inside a nested KVM host. It came up shut off, with autostart disabled, and kept the original UUID, MAC, and instance id. After boot on that host's own NAT, SSH and the guest agent worked. The backup's marker file was present. Files written on the source after that backup were absent. The source guest was not modified, and the nested host was deleted afterward. |
| Legacy restore compatibility | Passed on a clean nested host with the gate off, then migrated to native on that host. The acceptance script still refuses a destination that already has native provisioning or state. Libvirt 9 rejected an itco watchdog added by libvirt 11; the script defined the domain without that watchdog and warned. Disk and cloud directories were mode 0755. After an ACPI shutdown, prepare and activate published state v2 and kept the legacy backup. UUID and MAC stayed the same, and guest identity matched after the next boot. Both test guests were then deleted. |
| Concurrency and the tested interruption | Passed. Delete, snapshot create, and a held lifecycle lock refuse the other writers. SIGKILL, SIGINT, and a read-only SIGTERM were recovered without changing the two long-running guests. |
| Install and upgrade from v2.1.0 | Passed. Existing configuration was unchanged. |
| Macvtap runtime | Not verified. An unplugged parent and a macvlan on it stay `LOWERLAYERDOWN`, so the guest cannot be reached. The management NIC was not used. |
| Docs and release notes | This report and [release-notes.md](release-notes.md). |
| Production gate and `v3.0.0` tag | Not done. The criteria above are not all met. |

## Evidence index

Detailed logs stay on the lab host under its phase 9 evidence directory.
They are not committed. They contain lab addresses, guest identifiers, and
must not be copied into git. The credential file used for the password-reset
check is mode `0600` and is not in that evidence tree. Disk images and
private keys are not part of the delivery archive.

The delivery set built from the commit that contains this report has four
pieces: a repository zip with git history, a `git am` patch from the
takeover commit `0d75bc6f2328505831f5130b0535e3bcc477e84c`, a SHA256 list of
the text logs, and a summary written from live git queries. Reproduce the
hash list on the lab host with `find` over the phase 9 evidence directory,
restricted to regular files whose names end in `.txt`, sorted, then
`sha256sum`. Do not add overlapping pytest runs together. The authoritative
full offline result remains `ecb4878` / lab `cd109d3`: 1305 passed, 4
skipped, 31 deselected, on both gates.
