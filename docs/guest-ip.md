# Bridge / Macvtap guest IP maintenance (`kvm-vm-ip`)

`kvm-vm-ip` is an optional, one-shot companion CLI for local, kvm-vm-managed
Bridge/Macvtap VMs. It is not a configuration controller. Use `kvm-vm-nat-ip`
for NAT DHCP reservations. Install/upgrade both the core and companion together
with `sudo sh ./install.sh`. For nonstandard executable locations, set
`KVM_VM_CORE` to the absolute path of the trusted, matching kvm-vm executable
(an administrator-controlled setting). `IP_DEST` overrides the install location.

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
- A family not requested is not rewritten in the guest configuration or YAML.
  Existing RA/Link-local settings are retained where the backend supports it;
  NM IPv6 `auto` retains RA/SLAAC and requests DHCPv6 when advertised, while
  explicit `dhcp` mode follows NetworkManager's DHCPv6 semantics. Switching
  methods can change RA behavior; check it on your network. Runtime validation
  checks address/default-route presence, not DHCP lease origin, DNS resolution,
  external reachability or absence of every additional runtime address.
- `--config-only` does not directly edit the guest, but still updates the seed
  by default. Cloud-init may consume the changed seed on a later boot. Combine
  with `--no-seed-update` for a YAML-only change. A shut-off VM requires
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
  returns 1 for mismatch, 2 for unknown static address, otherwise 0.

## Failure handling

The existing lifecycle lock covers mutation and dry-run. External virsh/guest
changes do not honor this lock; avoid concurrent maintenance. There is no
cross-system transaction. Guest file backups or NM property snapshots are
stored in `/var/backups/kvm-vm-ip/` in the guest. Normal apply/verify failure
attempts to restore the original guest settings. RPC timeouts, abrupt process
termination or rollback failures can leave partial changes. Inspect the console,
backup, saved YAML, `virsh dumpxml` and live CD-ROM before retrying. A failed
seed exchange attempts to restore the old file and reinsert it; the reported
`.ip-seed-*` staging directory is retained on failure. If media is detached,
restore the original canonical seed if necessary, then use
`virsh change-media VM TARGET --insert /absolute/path/to/seed.img --live` only
after inspecting its source and the saved staging files. Do not delete staging
files or a stale lifecycle lock until the VM and disk state are verified.
Use the same desired values to retry, or `--config-only` after verifying guest
settings. No background services, database or automatic drift reconciliation.

## Validation status

Development implementation; offline tests are in `tests/test_guest_ip_tool.py`.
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
