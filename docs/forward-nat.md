English | [繁體中文](forward-nat.zh-TW.md)

# NAT VM port forwarding (kvm-vm-forward)

`kvm-vm` itself never modifies host firewalls, libvirt networks, or hooks.
`kvm-vm-forward` is an optional standalone companion tool that manages IPv4
port forwarding for VMs on a libvirt NAT network using libvirt's documented
`iptables` + QEMU hook approach.

Before adopting it, read [Drawbacks and limitations](#drawbacks-and-limitations)
and [Networking: Exposing ports from a NAT VM](networking.md#exposing-ports-from-a-nat-vm)
to decide whether a reverse proxy, `<forward mode='open'/>`, or bridge/Macvtap
is a better fit for your host.

- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Rule storage and format](#rule-storage-and-format)
- [Commands](#commands)
- [How the hooks and chains work](#how-the-hooks-and-chains-work)
- [Preflight checks](#preflight-checks)
- [Drawbacks and limitations](#drawbacks-and-limitations)
- [Testing](#testing)

## Prerequisites

- Linux KVM host; mutating commands run as root (for example via `sudo`)
- Python 3.8 or later with PyYAML (same as `kvm-vm`)
- `virsh` with libvirt **6.5.0 or newer** (required for native
  `/etc/libvirt/hooks/qemu.d/` and `network.d/` drop-in directories)
- `iptables` (on Debian 13 and RHEL/AlmaLinux 9 this defaults to
  `iptables-nft`); `nft`, `ss`, and `ip` are used for diagnostics when present
- Kernel IPv4 forwarding enabled: `net.ipv4.ip_forward = 1`
- An active libvirt virtual network with `<forward mode='nat'/>`
- **Libvirt `firewall_backend` set to `iptables` (not `nftables`)**:
  - Set `firewall_backend = "iptables"` in `/etc/libvirt/network.conf`, then
    restart the network daemon and the NAT network:
    ```bash
    # Debian / Ubuntu (monolithic daemon)
    sudo systemctl restart libvirtd
    # RHEL / Rocky / AlmaLinux 9+ (modular daemons)
    sudo systemctl restart virtnetworkd

    # Restart the NAT network so the backend takes effect
    sudo virsh net-destroy default && sudo virsh net-start default
    ```
  - Why: libvirt 10.4+'s native `nftables` backend creates a separate
    `table ip libvirt_network` whose `guest_input` chain rejects new inbound
    connections, blocking rules added via libvirt's documented `iptables` hook.
    On modern distros `iptables` translates through `iptables-nft` into the
    same kernel `nf_tables` engine, so data-plane performance is effectively
    identical.
- **A fixed guest IP** (dynamic DHCP without reservation is rejected):
  - Recommended: use the optional [`kvm-vm-nat-ip`](nat-ip.md) companion tool
    to manage libvirt DHCP host reservations without editing guest files or
    YAML (`--from-lease` locks a running VM's current IP with zero disruption):
    ```bash
    sudo kvm-vm-nat-ip pin web01 --from-lease
    # Or assign an explicit IP:
    sudo kvm-vm-nat-ip pin web01 --ip 192.168.122.50
    ```
  - Or add the reservation manually with `virsh net-update`:
    ```bash
    sudo virsh net-update default add ip-dhcp-host \
      "<host mac='52:54:00:aa:bb:01' name='web01' ip='192.168.122.50'/>" \
      --live --config
    ```
  - Or configure `network.ipv4.method: static` in `kvm-vm` with an address
    inside the NAT subnet and **outside** the dynamic DHCP range.

Run the read-only preflight check first:

```bash
sudo kvm-vm-forward check web01
```

## Installation

`sudo ./install.sh` installs `/usr/local/sbin/kvm-vm-forward` and creates
`/etc/kvm-vm/forwards`. To install only this tool:

```bash
sudo install -Dm0755 tools/kvm-vm-forward /usr/local/sbin/kvm-vm-forward
sudo install -d -m0755 /etc/kvm-vm/forwards
```

## Rule storage and format

Each VM's rules are saved as `/etc/kvm-vm/forwards/<vm>.yaml` (overridable via
`KVM_VM_FORWARD_DIR`):

```yaml
version: 1
vm: web01
enabled: true
network: default
bridge: virbr0
guest_ip: 192.168.122.50
# Optional VM-level defaults (overridable per rule):
listen_ip: 203.0.113.5
interface: eth0
default_allow: []
default_deny: []
rules:
  - protocol: tcp
    host_port: "443"
    guest_port: "443"
    deny:
      - 198.51.100.0/24
    comment: HTTPS
  - protocol: tcp
    host_port: "2222"
    guest_port: "22"
    allow:
      - 203.0.113.10
      - 192.0.2.10-192.0.2.20
    comment: SSH admin
  - protocol: udp
    host_port: "6000-6010"
    guest_port: "6000-6010"
    comment: Media UDP
```

Rule fields:

| Field | Meaning |
|---|---|
| `protocol` | `tcp`, `udp`, or `both` (`both` expands into explicit `tcp` and `udp` rules). |
| `host_port` | Single port (e.g. `"443"`) or range (e.g. `"8000-8010"`). |
| `guest_port` | Defaults to `host_port`. Ranges support identical 1:1 ranges, range-to-single-port (N:1), and equal-width shifted ranges (e.g. `8000-8010` to `9000-9010`, using kernel `baseport` syntax). |
| `allow` / `deny` | Optional, mutually exclusive; defaults to allowing all sources. Accepts IPv4 addresses (`203.0.113.10`), CIDRs (`198.51.100.0/24`), or start-end ranges (`192.0.2.10-192.0.2.20`, summarized into exact CIDRs without requiring `xt_iprange`). |
| `access: all` | Input-only override (`--file` or `--rule`) to explicitly allow all sources on a rule when VM-level `default_allow` or `default_deny` is set. |
| `listen_ip` / `interface` | Optional host IPv4 or ingress interface filter. When omitted, defaults to `! -i <virbr> -m addrtype --dst-type LOCAL` so outbound VM traffic is never hijacked. |
| `comment` | Optional single-line note (max 120 characters). |

## Commands

```text
kvm-vm-forward check [<vm>] [--network <net>] [--guest-ip <ip>] [--json]
kvm-vm-forward set <vm> (--rule <spec> ... | --file <rules.yaml>)
                   [--network <net>] [--guest-ip <ip>]
                   [--listen-ip <ip>] [--interface <ifname>]
                   [--allow <ip|cidr|range> ...] [--deny <ip|cidr|range> ...]
                   [--disabled] [--no-apply] [--dry-run] [--force-host-port]
kvm-vm-forward list [<vm>] [--all | --enabled | --disabled] [--json]
kvm-vm-forward show <vm> [--json]
kvm-vm-forward status [<vm>] [--json]
kvm-vm-forward enable <vm> [--no-apply] [--dry-run] [--force-host-port]
kvm-vm-forward disable <vm> [--no-apply] [--dry-run]
kvm-vm-forward delete <vm> [--yes] [--no-apply] [--dry-run]
kvm-vm-forward rebuild [--no-apply] [--dry-run] [--force-host-port]
```

### Create or replace rules (`set`)

Running `set <vm>` again **replaces** that VM's previous rule file, generated
hook section, and (for running VMs) live `iptables` chains:

```bash
# Preview without changing files, hooks, or iptables
sudo kvm-vm-forward set web01 \
  --rule tcp:443,deny=198.51.100.0/24,comment=https \
  --rule tcp:2222:22,allow=203.0.113.10\;192.0.2.10-192.0.2.20,comment=ssh \
  --rule udp:6000-6010 \
  --dry-run

# Apply (updates live iptables immediately for running VMs without rebooting them)
sudo kvm-vm-forward set web01 \
  --rule tcp:443,deny=198.51.100.0/24,comment=https \
  --rule tcp:2222:22,allow=203.0.113.10\;192.0.2.10-192.0.2.20,comment=ssh \
  --rule udp:6000-6010

# Load from a declarative YAML file (for Git-managed rules)
sudo kvm-vm-forward set web01 --file infra/forwards/web01.yaml
```

The `--rule` syntax is `PROTO:HOST_PORT[:GUEST_PORT][,key=value,...]`, with `;`
separating multiple entries in `allow` or `deny` (quote or escape `;` in the
shell).

### List, inspect, toggle, delete, and rebuild

```bash
# List all configured rules (optional: --enabled, --disabled, --json)
sudo kvm-vm-forward list
sudo kvm-vm-forward list web01

# Show normalized YAML and generated iptables rules for one VM
sudo kvm-vm-forward show web01

# Check hook sync, FORWARD ordering, live drift, and orphan VMs/chains
# (exits 0 when clean, 1 when drift or orphans are found)
sudo kvm-vm-forward status

# Temporarily disable (keeps YAML, removes live iptables) and re-enable
sudo kvm-vm-forward disable web01
sudo kvm-vm-forward enable web01

# Permanently delete forwarding rules for a VM
sudo kvm-vm-forward delete web01 --yes

# Regenerate hooks from /etc/kvm-vm/forwards/*.yaml and reconcile live iptables
# (useful after host firewall reloads or manual YAML edits)
sudo kvm-vm-forward rebuild
```

## How the hooks and chains work

From all `enabled: true` configs in `/etc/kvm-vm/forwards/*.yaml`, the tool
generates two managed POSIX `sh` drop-in hooks and never modifies an existing
`/etc/libvirt/hooks/qemu` file:

1. **`/etc/libvirt/hooks/qemu.d/kvm-vm-forward`**:
   - On VM `start`, creates per-VM chains (`nat/KVMF_N_<hash8>` and
     `filter/KVMF_F_<hash8>`) and jumps to them from top-level
     `KVM_VM_FWD_NAT` (`PREROUTING` pos 1) and `KVM_VM_FWD_FLT` (`FORWARD` pos
     1, above `LIBVIRT_FWI`).
   - On VM `stopped`, removes that VM's chains and cleans up top-level jumps
     when no forwarded VMs remain active.
   - On `reconnect` (libvirt daemon restart), logs any error to syslog and
     always exits `0` so libvirt **never** kills running VMs.
   - Produces empty `stdout` so libvirt's `qemu.d/` XML filter pipeline stays
     untouched.
2. **`/etc/libvirt/hooks/network.d/kvm-vm-forward`**:
   - When a managed NAT network restarts (`started`), moves `KVM_VM_FWD_FLT`
     back to `FORWARD` position 1 ahead of `LIBVIRT_FWI`.

Rule safeguards:
- When `listen_ip` is omitted, `PREROUTING` rules match
  `! -i <virbr> -m addrtype --dst-type LOCAL` so outbound traffic from VMs is
  never hijacked.
- `FORWARD` rules match a second `-m conntrack --ctstate DNAT` so only DNAT-translated
  flows are accepted; `deny` entries emit `-j RETURN` in the VM's `nat` chain
  before the matching DNAT rule.

### Operator notices (never reboots VMs automatically)

`kvm-vm-forward` **never starts, stops, or reboots VMs**. It prints notices
when manual action is needed:

- **First-time hook installation**: libvirt scans `/etc/libvirt/hooks/` only at
  daemon startup. Live `iptables` rules are applied immediately for running
  VMs, but you should restart the libvirt daemon once (`sudo systemctl restart
  libvirtd` on Debian/Ubuntu, or `sudo systemctl restart virtqemud
  virtnetworkd` on RHEL 9+) so future VM starts invoke the hook. Restarting the
  daemon does **not** reboot running VMs.
- **VM is shut off**: config and hooks are updated; rules activate on next VM
  start.
- **Live DHCP lease mismatch**: if a running VM currently holds a different
  DHCP lease than its newly reserved IP, renew DHCP inside the guest or reboot
  it manually.
- **`--no-apply`**: updates YAML and hooks without touching live `iptables`.

## Preflight checks

Before changing anything, the tool checks and fails fast on:

1. Root privilege (for mutating commands) and required commands (`virsh`,
   `iptables`).
2. Libvirt version `>= 6.5.0`.
3. `net.ipv4.ip_forward == 1`.
4. `firewall_backend` is not `nftables` in `/etc/libvirt/network.conf`, no live
   `table ip libvirt_network` exists in `nft`, and `LIBVIRT_FWI` is present for
   the active NAT network.
5. Target libvirt network exists, is active, and uses `<forward mode='nat'/>`.
6. Target VM exists, is attached to that NAT network, and has a fixed IP
   (libvirt DHCP reservation, static `kvm-vm` definition outside DHCP pools, or
   explicit `--guest-ip` outside DHCP pools for unmanaged VMs). Dynamic DHCP
   VMs are rejected.
7. Port conflicts: intra-VM overlap, cross-VM overlap across enabled configs,
   duplicate `guest_ip` on the same NAT network, and local host listening
   sockets via `ss` (rejected by default to prevent accidental host SSH lockout
   on port 22; overrideable with `--force-host-port`; ignores `127.0.0.0/8`,
   `::1`, and `dnsmasq` on the NAT gateway).
8. IP/CIDR/range validity, `allow`/`deny` mutual exclusion, interface existence,
   and `listen_ip` validity.
9. Hook path safety (refuses symlinks and refuses to overwrite unmanaged hook
   files lacking `# Managed by kvm-vm-forward`).

## Drawbacks and limitations

Consider these trade-offs before using `kvm-vm-forward`:

1. **Requires `firewall_backend = "iptables"`**: runs counter to libvirt
   10.4+'s shift toward native `nftables`. If you want pure native `nftables`,
   use a `<forward mode='open'/>` network with `/etc/nftables.conf` or a host
   reverse proxy instead.
2. **Coupled to host firewall state**: reloading `ufw`, `firewalld`, or
   `nftables.service` can flush or reorder `PREROUTING`/`FORWARD` chains and
   interrupt forwarding until you run `sudo kvm-vm-forward rebuild`.
3. **Requires a static IP or DHCP reservation**: dynamic DHCP VMs are not
   supported; existing running VMs still need a guest DHCP renewal or manual
   reboot after a reservation is added.
4. **Decoupled from `kvm-vm` lifecycle**: `kvm-vm delete`, `clone`, and
   `reinstall` do not automatically delete or update files under
   `/etc/kvm-vm/forwards/`. Run `kvm-vm-forward delete <vm>` when removing a VM
   (`kvm-vm-forward status` highlights orphaned configs).
5. **IPv4 only**: does not configure IPv6 or `ip6tables`.
6. **No automatic host-local hairpin NAT**: connecting to the host's public
   IP:port from the host itself bypasses `PREROUTING`; connect directly to the
   VM's `guest_ip` from the host.
7. **Not a replacement for an L7 reverse proxy**: L4 DNAT maps one host port to
   one VM at a time. To share TCP 80/443 across multiple HTTP(S) VMs, run
   Nginx, Caddy, or HAProxy on the host.
8. **Single-host scope**: rules and hooks are host-local and are not migrated
   when restoring a VM backup to another host.

## Testing

Offline unit and mocked integration tests (using stub `virsh`/`iptables`/`nft`/`ss`,
making no host changes):

```bash
python3 -m pytest tests/test_forward_tool.py -v
```

For manual verification on a disposable KVM host (with
`firewall_backend = "iptables"` and `net.ipv4.ip_forward = 1`):

1. Prepare a VM on `default` NAT with a DHCP reservation or static IP.
2. Run `sudo kvm-vm-forward check <vm>` and confirm all checks pass.
3. Preview with `sudo kvm-vm-forward set <vm> --rule tcp:8080:80 --dry-run`,
   then apply without `--dry-run`.
4. On first hook creation, run the printed daemon restart command once
   (`systemctl restart libvirtd` or `virtqemud virtnetworkd`).
5. Connect to `<host-ip>:8080` from **another machine** on the LAN to verify
   connectivity, client IP preservation, `allow`/`deny`, `disable`/`enable`,
   `virsh reboot <vm>`, `virsh net-destroy && virsh net-start` (verifying the
   `network.d` hook restores `FORWARD` order), and `sudo kvm-vm-forward status`.
6. Clean up with `sudo kvm-vm-forward delete <vm> --yes` and verify all
   managed chains and hooks are removed.

Phase 9 used a disposable guest on its own NAT network, not the host's
default network. A listen address inside that subnet was refused. Host
port 22 and two overlapping rules were refused, and a dry-run wrote
nothing. One TCP rule and one UDP rule, limited to one operator source,
were applied on the host address outside the subnet. An outside machine
completed a TCP handshake to the guest and received a UDP reply. Delete
removed the config, both hook scripts, and the live rules. A later run restarted libvirtd once. QEMU process IDs did not change,
and SSH to the guest still worked. An ACPI shutdown removed the live
rule. Starting the guest put it back, and an outside TCP connection
through that rule reached the guest. Changing the DHCP reservation
while the forward was enabled was refused. Stopping and starting that
NAT network left the forward jumps first.
