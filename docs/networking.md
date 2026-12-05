English | [繁體中文](networking.zh-TW.md)

# Networking

Each VM has one network card, attached in one of three modes. Different VMs on
the same host can use different modes.

- [Choose a mode](#choose-a-mode)
- [Bridge mode](#bridge-mode)
  - [Bridged guests and the host firewall](#bridged-guests-and-the-host-firewall)
- [NAT mode](#nat-mode)
  - [Exposing ports from a NAT VM](#exposing-ports-from-a-nat-vm)
- [Macvtap mode](#macvtap-mode)
- [IP addresses](#ip-addresses)
- [Find a VM's address](#find-a-vms-address)

## Choose a mode

| | Bridge | NAT | Macvtap |
|---|---|---|---|
| Other machines on the LAN can reach the VM | Yes | No (outbound only) | Yes |
| The KVM host can reach the VM over the network | Yes | Yes | **No** |
| What the host needs first | A Linux bridge, such as `br0` | A libvirt NAT network, usually `default` | A free physical Ethernet interface |
| Good for | Servers on the LAN | Labs, tests, a first try | LAN servers when the host's interface cannot become a bridge |

kvm-vm never creates, changes or deletes host bridges, libvirt networks or
physical interfaces. Set them up first with your distribution's tools.

## Bridge mode

Bridge mode is the default. When `network.mode` and `network.bridge` are left
out, the VM is attached to `br0`.

```yaml
network:
  mode: bridge
  bridge: br0
  ipv4:
    method: dhcp
```

This is the same as `virt-install --network bridge=br0,model=virtio,mac=...`.

`KVM_VM_BRIDGE=name` selects bridge mode and the bridge at run time. A definition
that sets only `network.bridge`, without `mode`, also uses bridge mode.

kvm-vm does not create this bridge. When the host address is still on the
physical NIC, [kvm-vm-bridge](bridge-host.md) can move that NIC into a new
bridge and roll the change back if you do not confirm it.

### Bridged guests and the host firewall

A Linux bridge normally forwards frames without consulting iptables. When the
`br_netfilter` module is loaded and `net.bridge.bridge-nf-call-iptables` is
`1`, bridged IPv4 is sent through the filter `FORWARD` chain. Docker hosts
often load `br_netfilter` and set the `FORWARD` policy to `DROP`, with
`ACCEPT` rules only for `docker0` and libvirt's `virbr0`.

What that looks like: the host can ping and SSH to the guest, because that
traffic stays on the bridge and does not use `FORWARD`. The guest can ARP for
its gateway, but IPv4 to the gateway is dropped, and other machines cannot
reach the guest. ARP is not filtered as IPv4.

`kvm-vm create`, `clone` and `reinstall` (including `--dry-run`) warn when
the VM's bridge is in this state. `validate` does not: it stays offline and
does not inspect the host. `kvm-vm-bridge create` (including `--dry-run`) and
`confirm` warn as well, including before the bridge exists, using the global
sysctl. The warning does not change any firewall rule, and it does not refuse
the command. The check reads
the `FORWARD` chain only. It does not follow a jump to `DOCKER-USER` or
another chain, and it can miss a `DROP` that matches before a later `ACCEPT`.
Treat it as a hint.

Allow the bridge without changing the `FORWARD` policy to `ACCEPT`. Setting
the policy to `ACCEPT` would also accept forwarded traffic for every other
interface.

```bash
sudo iptables -C FORWARD -i br0 -j ACCEPT 2>/dev/null || sudo iptables -I FORWARD 1 -i br0 -j ACCEPT
sudo iptables -C FORWARD -o br0 -j ACCEPT 2>/dev/null || sudo iptables -I FORWARD 1 -o br0 -j ACCEPT
```

Replace `br0` with your bridge. These rules disappear on reboot unless you
save them with the same mechanism that keeps the `DROP` policy (for example
`iptables-persistent`, an nftables ruleset, or a firewalld direct rule). Do
not flush the filter table, and do not turn the host firewall off.

Writing `0` to `/sys/class/net/br0/bridge/nf_call_iptables` does not turn this
off. The kernel passes a bridged IPv4 frame to iptables when either the
global sysctl or that per-bridge bit is set (`br_nf_pre_routing` returns
`NF_ACCEPT` only when both are clear). A new bridge often shows `0` in sysfs
while `net.bridge.bridge-nf-call-iptables` is still `1`, and guest IPv4 is
still filtered. The same OR applies to `bridge-nf-call-ip6tables`. Clearing
the global sysctl would affect every bridge on the host, including Docker's,
so it is not a way to exempt one KVM bridge. Use the `FORWARD` rules above.

IPv6 has the matching `net.bridge.bridge-nf-call-ip6tables` sysctl. The
warning is about IPv4, which is the path that fails on a typical Docker host.

## NAT mode

NAT mode attaches the VM to a libvirt virtual network. libvirt's usual `default`
network uses the `virbr0` bridge, gives out addresses with DHCP, and NATs
outbound traffic. The VM can reach the internet; other machines cannot reach the
VM.

```yaml
network:
  mode: nat
  libvirt_network: default
  ipv4:
    method: dhcp
```

This is the same as `virt-install --network network=default,model=virtio,mac=...`.
[`examples/ubuntu24-nat.yaml`](../examples/ubuntu24-nat.yaml) is a complete
example.

Before `create` or `clone`, kvm-vm checks that the network exists, is active and
uses NAT forwarding. If it exists but is not active:

```bash
sudo virsh net-start default
sudo virsh net-autostart default
```

Use DHCP with NAT: libvirt then hands out the addresses. A static address also
works, but you must keep it inside the NAT subnet and away from the DHCP range
and any reservations. To toggle a NAT VM between dynamic DHCP and a fixed IP
(libvirt DHCP reservation) without editing YAML or guest files, use the
optional [`kvm-vm-nat-ip`](nat-ip.md) companion tool.

### Exposing ports from a NAT VM

When the LAN or provider can give the VM its own address, prefer
[Bridge mode](#bridge-mode) or [Macvtap mode](#macvtap-mode). When the host has
a single external IP or you intentionally want to expose only selected ports
from a NAT VM, common approaches include the following. For all host-forwarding
approaches, **fix the VM's internal IP first** (static IP or a libvirt DHCP
host reservation) so a lease change never redirects traffic to another guest:

| Approach | Protocols | Preserves client IP | Modifies host DNAT / FORWARD | Best fit |
|---|---|---|---|---|
| Host reverse proxy (Nginx / Caddy / HAProxy) | HTTP(S) / TCP / UDP | HTTP headers; L4 needs PROXY protocol | No (Host → `virbr0`) | Sharing TCP 80/443 across multiple web VMs and central TLS; unaffected by libvirt firewall backends |
| `systemd-socket-proxyd` | TCP only | No | No (Host → `virbr0`) | Lightweight TCP forwarding with no extra packages |
| libvirt `<forward mode='open'/>` + `/etc/nftables.conf` | TCP / UDP | Yes | Yes (owned cleanly by host nftables) | Cleanest pure-nftables kernel forwarding (`kvm-vm` `mode: nat` requires `mode='nat'`, so attach VMs to an `open` network's `virbrX` using `mode: bridge`) |
| Optional [`kvm-vm-forward`](forward-nat.md) (`iptables` + libvirt hooks) | TCP / UDP (ports, ranges, allow/deny) | Yes | Yes (managed chains + drop-in hooks) | Keeping libvirt's `default` NAT network while managing kernel-level port forwarding declaratively |
| Tunnel / overlay (Cloudflare Tunnel, Tailscale, WireGuard) | Tool-dependent | Tool-dependent | No | No inbound host ports required, or host sits behind CGNAT |

#### Libvirt 10.4+ `nftables` backend caveat

Starting in libvirt 10.4.0, libvirt introduced a native `nftables` firewall
backend (configured via `firewall_backend` in `/etc/libvirt/network.conf`).
When active, libvirt creates an independent `table ip libvirt_network` whose
`guest_input` chain rejects new inbound packets destined for `virbr0`. Because
Netfilter requires every base chain attached to the same hook to accept a
packet, traditional `iptables -I FORWARD` rules (and even
`firewall-cmd --add-forward-port`) are still rejected by `libvirt_network`.

Check which backend is active (while a NAT network is active):

```bash
sudo nft list table ip libvirt_network   # output means nftables backend
sudo iptables -S LIBVIRT_FWI             # output means iptables backend
```

To use [`kvm-vm-forward`](forward-nat.md) or libvirt's documented `iptables`
hook procedure, set `firewall_backend = "iptables"` in
`/etc/libvirt/network.conf` and restart `libvirtd` / `virtnetworkd` and the
NAT network. On Debian 13 and RHEL/AlmaLinux 9, `iptables` runs through
`iptables-nft` on the same kernel `nf_tables` engine, so packet-forwarding
performance is virtually identical. See
[NAT VM port forwarding (kvm-vm-forward)](forward-nat.md) for usage, checks,
and drawbacks.

## Macvtap mode

Macvtap puts the VM directly on the physical LAN through one of the host's
Ethernet interfaces (the **parent**), without turning that interface into a
Linux bridge.

```yaml
network:
  mode: macvtap
  parent: eno1
  ipv4:
    method: dhcp
```

Or switch an existing definition at run time:

```bash
sudo KVM_VM_MACVTAP=eno1 KVM_VM_IPV4=dhcp \
  kvm-vm create examples/ubuntu24-web01.yaml
```

Replace `eno1` with your interface. For a static address, use `ipv4.address`,
`gateway` and `dns`, or `KVM_VM_IPV4`, `KVM_VM_GATEWAY` and `KVM_VM_DNS`.
`KVM_VM_MACVTAP` also switches bridge and NAT definitions to Macvtap. Do not set
`KVM_VM_BRIDGE` at the same time; kvm-vm refuses the combination.

### Macvtap limitations

- **The host cannot reach the VM over the network.** This covers SSH, ping and
  every other IP service, even on the same subnet. Connect from another machine
  on the LAN. `list --ips` showing an address does not mean the host can reach it.
- **Manage the VM from the host with the serial console.** Run
  `sudo kvm-vm console NAME`. To log in there with a password, turn on
  [console password login](access.md#console-password-login) before you create
  the VM; passwords are locked by default. Without it, set the password
  offline ([Regain access](access.md#set-the-management-users-password)).
- **One network card per VM.** kvm-vm does not add a second NAT or management
  card. Whether VMs in different modes can talk to each other depends on your
  routing and firewalls.

### Parent interface requirements

- The parent must exist, be up, and be a standalone Ethernet interface. kvm-vm
  checks it through `/sys/class/net` and `ip -j -d link`.
- It cannot be a member of a Linux bridge or bond. If `eno1` is already in
  `br0`, use another interface for Macvtap.
- Wi-Fi, bonds, VLAN interfaces, bridges and enslaved interfaces are not
  supported.
- Macvtap always uses its `bridge` forwarding mode, so VMs on the same parent can
  reach each other.

`validate` checks the definition only. `create --dry-run` also inspects the
parent on the host.

### LAN requirements

The LAN must accept extra MAC addresses on the host's switch port and give the VM
an address (DHCP or a static address you assign). kvm-vm cannot check this.
Switch or provider limits on MAC addresses can block the VM even when every local
check passes. Ask your network administrator.

### Saved settings

`create` and `clone` save the network attachment in the effective definition.
`reinstall` keeps it and ignores `KVM_VM_MACVTAP` and other overrides. When you
restore a definition on another host, make sure a suitable parent exists there.

Static addresses, LAN DHCP, guest agent address discovery and the VM lifecycle
passed [real-host acceptance](plans/20261019_macvtap-console/ticket-05-validation.md).
Your LAN must still meet the requirements above.

## IP addresses

| `ipv4.method` | Meaning |
|---|---|
| `dhcp` (default) | Get an address from DHCP. |
| `static` | Use `address` (with prefix, such as `192.168.10.51/24`), `gateway` (required) and `dns` (optional list). |
| `disabled` | No IPv4. |

IPv6 is `disabled` by default. See the [field reference](configuration.md#network)
for the other options.

### Local duplicate static IP checks

When `kvm-vm create`, `clone` or `reinstall` (including `--dry-run`) runs with
a static address (`method: static`), kvm-vm checks for **local-host** IP
conflicts before proceeding (`validate` remains offline and checks only format,
`address != gateway`, and non-network/broadcast addresses):

- **Checked locally**:
  1. Non-loopback addresses assigned to KVM host interfaces (`ip -j addr show`);
  2. Static addresses in `/etc/kvm-vm/definitions/*.yaml` for existing libvirt
     domains attached to the same network (`bridge`, Macvtap `parent`, or NAT
     network)—covering **shut-off VMs**, `clone` source VMs, and QGA-less
     Macvtap VMs;
  3. Libvirt NAT `<dhcp><host>` reservations when `mode: nat`;
  4. Live addresses of running VMs on the same network attachment
     (`virsh domifaddr` with a short timeout), catching unmanaged domains.
- **Not checked**: kvm-vm does not send active LAN ARP/ICMP probes and cannot
  detect addresses used by other physical machines or other KVM hosts on the
  LAN; keep cross-host IP allocation in your IPAM.
- **Pre-staging a replacement VM**: to build a replacement with the same static
  IP before shutting down or removing the old VM, pass
  `--no-start --allow-ip-conflict` (or `vm.start: false` with
  `--allow-ip-conflict`). Conflicts are logged as warnings and the new VM stays
  shut off; `--allow-ip-conflict` is refused if the VM would start immediately.

Phase 9 checked this on an isolated bridge and one disposable NAT network.
Host-owned addresses, a shut-off native guest, a running native guest, a
legacy definition, and a NAT reservation were refused before any domain
was created. The same static address on a different bridge passed
dry-run. After the shut-off domain's bridge was changed in libvirt, the
check followed the new bridge. Unreadable native provisioning failed
closed instead of falling back to an effective YAML. Stopping the guest
agent did not hide a static provisioning claim, and the refusal returned
within one second. `--allow-ip-conflict` without `--no-start` was refused.
The check still does not probe the rest of the LAN. Macvtap parent
changes were not part of that run.

## Find a VM's address

```bash
sudo kvm-vm list --ips
sudo kvm-vm status web01
```

kvm-vm asks libvirt for addresses from three sources: the QEMU guest agent, the
libvirt DHCP leases, and the host's ARP table. This is slower than a plain `list`.

- NAT VMs appear in libvirt's DHCP leases.
- Bridge and Macvtap VMs usually get their address from a DHCP server that
  libvirt does not know about. Their address then comes from the guest agent,
  which needs `cloud_init.qemu_guest_agent: true` (the default).
- The guest agent is installed at first boot. Wait until cloud-init has finished
  before relying on `list --ips`.

### IPv6 neighbor discovery on a virtio Macvtap NIC

On the Phase 9.4 lab host, a static IPv6 address worked while the peer had a
neighbor entry, then became unreachable when the entry expired or was cleared.
On the hypervisor, compare the guest's solicited-node multicast membership
with `ip maddr show dev MACVTAP_DEVICE`. Repeat the connectivity check from an
independent peer with an empty neighbor entry.

Shut off the VM and run `kvm-vm trust-macvtap NAME` to enable this setting for its managed primary NIC. Read the risk prompt and enter exactly `yes` in the terminal. The setting takes effect on the next start.

On an isolated network where the administrator trusts the guest to change
its receive filters, setting `trustGuestRxFilters='yes'` on the persistent
libvirt `<interface type='direct'>` with model `virtio` propagated the
missing multicast membership after a full shutdown and start. The peer then
resolved the guest and connected over IPv6. This setting also propagates
guest MAC, unicast filter and VLAN changes. Review those permissions before
selecting it for a network. [Libvirt direct interface reference](https://libvirt.org/formatdomain.html#direct-attachment-to-physical-interface).
