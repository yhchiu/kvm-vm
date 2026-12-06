# Bridge / Macvtap guest IP maintenance (`kvm-vm-ip`)

`kvm-vm-ip` is an optional, one-shot companion CLI for local, kvm-vm-managed
Bridge/Macvtap VMs. It is not a configuration controller. Use `kvm-vm-nat-ip`
for NAT DHCP reservations. Install/upgrade both the core and companion together
with `sudo sh ./install.sh`. For nonstandard executable locations, set
`KVM_VM_CORE` to the absolute path of the trusted, matching kvm-vm executable
(an administrator-controlled setting). `IP_DEST` overrides the install location.

## RHEL-family bridge and Macvtap guests

`set` stages the new address in the managed seed and prints a reboot notice. New managed guests with a declared RHEL-family image enable cloud-init network updates at boot. For custom images, set the matching `vm.os_variant`. Cloud-init will render the managed NIC configuration at each boot, so put persistent network changes in the managed definition.

On an existing guest, configure the boot event once as root before restarting. Add the following to `/etc/cloud/cloud.cfg.d/91-kvm-vm-network.cfg`, reconciling any site-specific cloud-init update policy. Then reboot and run `kvm-vm-ip check NAME` on the host. Without the boot event, the tested images kept their previous IP after reboot.

```yaml
updates: {network: {when: [boot-new-instance, boot]}}
```

On Ubuntu 26.04, the seed matches the primary NIC by MAC and keeps its kernel interface name. Use the observed interface name for guest-side diagnostics.

## Usage

```sh
sudo kvm-vm-ip list
sudo kvm-vm-ip show web01 --json
sudo kvm-vm-ip check web01
sudo kvm-vm-ip set web01 --ipv4 192.0.2.20/24 --dry-run
sudo kvm-vm-ip set web01 --ipv4 192.0.2.20/24 --yes
sudo kvm-vm-ip set web01 --ipv6 2001:db8::20/64 --gateway6 fe80::1 --dns6 2001:db8::53
sudo kvm-vm-ip set web01 --ipv4 192.0.2.20/24 --gateway4 192.0.2.1 --dns4 192.0.2.53 --ipv6 2001:db8::20/64
sudo kvm-vm-ip set web01 --ipv4 dhcp
sudo kvm-vm-ip set web01 --ipv6 dhcp
sudo kvm-vm-ip set web01 --ipv4 192.0.2.20/24 --config-only --no-seed-update
```

Omitted fields retain their saved YAML values, not inferred guest values.
Use comma-separated DNS addresses, `--dns4 none` / `--dns6 none` to clear
static DNS, or `--gateway6 none` to omit the IPv6 default gateway. IPv4 static
configuration requires a gateway. When changing subnets, specify a new gateway
if the old on-subnet gateway is no longer on-subnet. `--ip`, `--gateway`, `--dns`
and `--dhcp` are IPv4 convenience aliases. `dhcp` clears the target family's
static settings. Existing `disabled` means no managed static/DHCP address,
not disabling the kernel IPv6 stack. This CLI does not implement disabling
an IP family, multi-address management or changing RA policy explicitly.

## Behavior and requirements

- A running guest, working QEMU Guest Agent with guest-exec enabled, Python 3,
  iproute2, timeout/flock, and an identifiable simple network configuration.
  Netplan also needs PyYAML in the guest (normally installed with cloud-init).
  Intended backends: single cloud-init Netplan file, simple cloud-init ifupdown
  file, or one active Ethernet NetworkManager profile. Complex configuration,
  multiple virtual NICs, and unknown backends are rejected. Native networkd
  configuration, Windows, VLAN/bonding, policy routing, custom on-link routes,
  prefix delegation and arbitrary guest configurations are outside scope.
- A local QEMU connection, canonical effective YAML/state, matching live and
  persistent NIC identity, and no conflicting recovery metadata or disk jobs.
  Local IP conflict checks are best effort, not a replacement for network IPAM
  or conflict checks on other hosts. Ensure the chosen address is available.
- The default operation plans and confirms, stages a new seed, updates the
  guest's persistent settings via QGA, verifies the requested address/default
  gateway, atomically updates YAML and exchanges the seed. The guest is not
  rebooted. Network activation may interrupt both families temporarily. Use
  the console or another out-of-band path and a maintenance window.
- When reactivating a profile, the tool waits for a previously observed static address in the unchanged family to return before reporting success.
  A family not requested is not rewritten in the guest configuration or YAML.
  Existing RA/Link-local settings are retained where the backend supports it;
  NM IPv6 `auto` retains RA/SLAAC and requests DHCPv6 when advertised, while
  explicit `dhcp` mode follows NetworkManager's DHCPv6 semantics. Switching
  methods can change RA behavior; check it on your network. Runtime validation
  checks address/default-route presence, not DHCP lease origin, DNS resolution,
  external reachability or absence of every additional runtime address.
- `--config-only` does not directly edit the guest, but still updates the seed
  by default. Cloud-init may consume the changed seed on a later boot. Combine
  with `--no-seed-update` for a YAML-only change. Other shut-off VMs require
  `--config-only`. With `--no-seed-update`, the old seed may be used on a later
  cloud-init rerun. Reinstall uses the current saved YAML.
- Seed rebuilding only regenerates `network-config` and `seed.img`, keeping
  `user-data`, `meta-data`, instance ID and the canonical source path. For a
  running VM the read-only CD-ROM is ejected and reinserted with `--live`,
  without `--force`; persistent XML already points at the canonical path.
  A successful media change does not force cloud-init to run. Do not run
  `cloud-init clean` to apply routine IP changes.
- `show`, `list`, `check` compare observed global addresses on the target MAC
  with configured addresses; `MATCH` is address presence, not proof of full
  configuration consistency. `UNKNOWN` means unavailable observation;
  `DHCP` and `UNMANAGED` do not assert lease or disabled-stack status. `check`
  returns 1 for mismatch or pending operation, 2 for unknown static address, otherwise 0.

## Failure handling

The lifecycle lock covers mutation and dry-run. External virsh, external backup
programs and guest changes do not honor this lock; avoid concurrent maintenance.
Guest, policy and media do not form an atomic distributed transaction.

Before a write, the tool creates a durable private journal at
`$KVM_VM_STATE_DIR/.ip-operations/NAME.json` (default state directory:
`/var/lib/kvm-vm/state`). It binds the operation to a Domain UUID, ownership
fingerprint, old/requested IP policy, seed input hashes and unique guest
operation tokens. The journal is not a new configuration authority. It contains
IP addresses and management identifiers; keep it private. Pending operations
block **all lifecycle and IP/NAT IP/Forward CLI writes sharing that state directory**,
including new allocations, until recovery. Read-only drift inspection remains
available; `check` returns 1 for a pending operation. A failed dry-run creates
no journal.

```sh
sudo kvm-vm-check --drift web01
sudo kvm-vm-ip recover web01          # inspect the pending record (exit 1)
sudo kvm-vm-ip recover web01 --resume --yes
# Or, if you choose the previous saved IP policy instead:
sudo kvm-vm-ip recover web01 --rollback --yes
```

Choose one recovery direction after inspecting the guest via console, current
policy, XML and any seed staging files. Resume reapplies the requested policy;
rollback reapplies the **previous saved policy**, not an exact rollback of
arbitrary pre-existing guest settings or the previous ISO bytes. Only the
originally requested families are changed in the guest. Config-only and
no-seed-update retain their original meaning during recovery. Automatic guest
rollback to an old `disabled` family is unsupported; choose resume or manual
recovery. DNS reachability and exact DHCP lease provenance are not certified.

For guest writes, recovery requires the guest to be running and QGA available.
The recovery request takes the same guest maintenance flock as the original
RPC and durably fences its token before issuing a fresh one. If the guest
command is still running, wait for it to finish (bounded by the existing guest
timeout) and retry recovery. Never delete guest operation markers or backups
under `/var/backups/kvm-vm-ip/` during recovery. An attempt uses
`operation-TOKEN` and `network-TOKEN` there, so the guest backup is
identifiable even if its QGA response was lost. These private markers stop a
late/repeated original RPC from applying after the fence; they do not stop
external guest commands. A failed apply may already have attempted backend
rollback. If the backend cannot safely plan the next update (for example a
disconnected ifupdown or inactive NM profile), repair it via console first.

The tool rechecks UUID, ownership, non-IP policy, NIC, conflicts and seed inputs;
unexpected changes fail closed. It regenerates the selected seed from unchanged
`user-data` and `meta-data`, tolerating an empty live CD-ROM only at the verified
managed target. It verifies the requested address/default route through the
backend, saved policy, generated network-config and XML attachment. The actual
mounted ISO contents and external reachability remain outside this guarantee.
Only then are recorded attempt staging directories and the journal removed.
Do not blindly reuse an interrupted stage or delete its backup files. Retained
stages from older tool versions are not automatically adopted or removed.
Before upgrading from the pre-journal tool, ensure no old guest IP command is
still active and manually reconcile any pre-existing partial IP updates.

**SIGTERM, SIGKILL or host crash:** a directory-based `.lifecycle-lock` may
remain. Inspect its `owner` record, confirm the original host process is no
longer running (a PID alone can be reused), and confirm there is no active
host-side maintenance command. After inspecting the VM/storage and retaining
all recovery artifacts, remove only that stale lock's `owner` file and empty
lock directory, then use `recover`. Do not remove a live lock or the pending
journal to bypass safety checks. Read-only drift can be used before lock removal.
With multiple pending journals, inspect each named VM. Both resume and rollback
refuse until all address claims have been reconciled. Preserve the journals,
compare old and requested addresses across the affected VMs, and verify each
guest, policy and seed before clearing any record under the lifecycle lock.
For host-side recovery of a detached media file or corrupted journal, use the
console, verified UUID, original guest backups and recorded files to reconcile
all three layers manually. Do not blindly apply the saved phase. If automatic
recovery cannot run, an administrator must explicitly verify consistency and
ownership (or permanently retire the affected VM), archive the journal and
related staging privately, then clear the active journal under the lifecycle
lock; there is deliberately no force-clear CLI.

No new daemon, database, automatic reboot or automatic reconciliation is added.
External virsh, the host bridge helper, guest configuration tools and backup programs must be coordinated manually. In particular,
never take a disk/management backup during a pending IP operation. See the
[Phase 9.4 acceptance checklist](../tests/V3_PHASE_9_4_VALIDATION.md).

## Validation status

Development implementation; offline tests are in `tests/test_guest_ip_tool.py`
and `tests/test_guest_ip_recovery.py`. The following is historical Phase 9
evidence from before the journal/fence changes, not verification of Phase 9.4.
Phase 9 verified Debian 12 netplan on an isolated bridge for static IPv4, added
IPv6 without dropping IPv4 or link-local, and kept the instance ID across a
reboot. The same host later used another disposable Debian 12 guest on an
isolated bridge. Its image backend was netplan. A dry-run named that backend
and did not change provisioning. A simple ifupdown file and, after that, one
NetworkManager Ethernet profile each accepted a static IPv4 change. The tool
reported the backend, verified the new address, and kept the instance ID and
the `user-data` and `meta-data` hashes. That NetworkManager profile set IPv6
to disabled, so link-local was not kept. Debian's NetworkManager ifupdown
plugin leaves a NIC unmanaged while `/etc/network/interfaces` still names it.
A later disposable guest started with static IPv4 and static IPv6. Changing
one family on netplan kept the other family and link-local, including across
an ACPI shutdown and start. ifupdown kept both during an IPv4 change.
NetworkManager kept the static IPv6 address; link-local remained, but its
interface identifier changed, and the verified-address line omitted IPv6 while
duplicate-address detection was still tentative. `--no-seed-update` left the
seed hashes unchanged. `--config-only` did not change the running addresses. Static to DHCP and
DHCP to static were checked with dnsmasq bound only to the isolated bridge.
A changed static address was still in effect after native reinstall; a
running guest must pass `--force`. The UUID and MAC stayed the same, and
the reinstall received a new instance ID. Making the cloud-init netplan
file immutable caused the guest write and its rollback to fail. The
running address, instance ID, provisioning file, and canonical seed
hashes stayed unchanged, and the staged seed was kept until the guest
was deleted. Forcing the first live CD-ROM insert to fail, after the
guest and provisioning already had the new address, restored the original
media. The canonical seed hashes and the instance ID stayed the same.
One extra static route that was not the default route stayed in the
rewritten netplan file and in the guest routing table when the managed
IPv4 address changed. Making the provisioning file immutable caused
the save to fail after the guest already had the new address. Retrying
the same command saved that provisioning and updated the seed. The
`user-data` and `meta-data` hashes stayed the same. While an external
snapshot was active, `set` exited before printing a guest backend. The
overlay was the active disk, so the owned disk could not be uniquely
verified. The address, instance ID, provisioning file, and canonical
seed hashes stayed unchanged. A DNS server bound only to the isolated
bridge answered one documentation name and did not answer another. The
guest resolved the served name to that bridge address before and after
an address change, and kept the same nameserver and default route. The
tool's own verify still checks the address and default route, not DNS.
Router advertisements for `fd00:192:0:2::/64` on that bridge gave a
guest with no static IPv6 policy one global address. After an IPv4
change, that address, link-local, and the advertised default route were
still present. The global address was briefly tentative, so the
verified-address line listed only the new IPv4 address.
A disposable guest with one libvirt backup checkpoint made `set` exit
before it printed a guest backend. The provisioning file, seed hashes,
instance ID, and running address stayed unchanged, and no seed staging
directory was left. The checkpoint was deleted while the guest was
still running. An IPv6 literal supplied as IPv4, an address without a
prefix, and the bridge's own address were refused. A persistent MAC
that no longer matched the native binding stopped the tool before it
could identify the primary NIC. Dry-run named netplan and changed
nothing. Without `--yes`, and without a terminal, the command was
cancelled. Moving the only netplan file aside made the guest report an
unsupported network configuration; the file was put back. `check` then
matched the original address. An active block copy made `set` stop
before it printed a guest backend and reported that a disk job was still
running. Aborting the copy left the original disk in place. SIGINT
during seed staging exited 130 before the guest write; the canonical
files stayed unchanged and the temporary directory was removed. SIGINT
after the staged seed image existed also exited 130. The tool said the
operation may have been partially applied and kept the staging
directory. Provisioning and the canonical seed stayed on the old
address, while the guest apply continued and the guest then used the
new address. The lifecycle lock was released in both cases. This update
is not atomic.
Macvtap was checked only as a shut-off config-only update. See
[Guest IP acceptance](../tests/GUEST_IP_ACCEPTANCE.md).

References: [virsh change-media](https://libvirt.org/manpages/virsh.html#change-media),
[NetworkManager settings](https://networkmanager.pages.freedesktop.org/NetworkManager/NetworkManager/nm-settings-nmcli.html).

## v3 development preview

For native state v2, the IP tool reads the bound persistent NIC and provisioning
policy, updates only IPv4/IPv6 policy fields, and uses the verified UUID for guest
and media operations. Existing Seed behavior and single-NIC writer restrictions
remain. Legacy state v1 still uses its effective definition. Native writes remain
gated; do not activate staged migration records. `--config-only` and
`--no-seed-update` retain their original semantics. No new dependency or daemon.

### Enterprise Linux guest agent permissions

On the AlmaLinux 9 and Rocky Linux 9 catalog images tested for Phase 9.4,
the default QGA RPC filter excluded `guest-exec` and `guest-exec-status`.
Enabling those RPCs allowed the guest script to start. With SELinux enforcing,
the agent domain still lacked permission to execute the network inspection
command. The supported workflow on those images is reboot-only. Config-only updates passed and left the running addresses intact.

The x86_64 AlmaLinux and Rocky Linux 8.10 and 10.3 GenericCloud images showed the same SELinux denial when QGA directly invoked the read-only `ip` query. Both 10.3 product previews reached the denial. On 8.10, the guest script also uses a subprocess argument unsupported by Python 3.6. The tested Rocky 8.10 image initially lacked the `python3` command.
