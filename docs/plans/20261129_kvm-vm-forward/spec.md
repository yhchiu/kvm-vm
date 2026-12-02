---
status: complete
date: 2026-11-29
---

# NAT port exposure docs and optional kvm-vm-forward companion tool

Add documentation for exposing ports from libvirt NAT VMs (Route A) alongside an
optional, standalone companion tool `tools/kvm-vm-forward` (Route B) that
manages IPv4 port forwarding via libvirt's documented `iptables` + hook model.

## Architecture decisions

- `kvm-vm` itself remains unchanged: it still does not modify host firewalls,
  libvirt networks or hooks, and does not perform drift correction.
- `kvm-vm-forward` is a standalone root CLI installed beside `kvm-vm-bridge`
  and `kvm-vm-check` (`/usr/local/sbin/kvm-vm-forward`).
- Rules live as per-VM YAML files under `/etc/kvm-vm/forwards/<vm>.yaml`
  (overridable via `KVM_VM_FORWARD_DIR`). Re-running `set <vm>` replaces that
  VM's stored rule set cleanly.
- Generated hooks use libvirt 6.5+ native drop-in directories so an existing
  administrator `/etc/libvirt/hooks/qemu` script is never overwritten:
  - `/etc/libvirt/hooks/qemu.d/kvm-vm-forward`
  - `/etc/libvirt/hooks/network.d/kvm-vm-forward` (keeps `KVM_VM_FWD_FLT` above
    `LIBVIRT_FWI` after `virsh net-start`)
- Managed `iptables` chains isolate tool state cleanly:
  - Top-level `nat/KVM_VM_FWD_NAT` (jumped at `PREROUTING` position 1) and
    `filter/KVM_VM_FWD_FLT` (jumped at `FORWARD` position 1).
  - Per-VM chains `KVMF_N_<sha256[:8]>` and `KVMF_F_<sha256[:8]>` (always 15
    chars, safely under the 28-char `iptables` limit).
  - Ingress selector defaults to `! -i <virbr> -m addrtype --dst-type LOCAL`
    (preventing outbound VM traffic hijacking) and can be narrowed with
    `listen_ip` and/or `interface`.
  - `FORWARD` rules match a second `-m conntrack --ctstate DNAT` so only
    DNAT-translated flows are accepted. iptables 1.8.9 rejects
    `--ctstatus DNAT`; that earlier match is not shipped. `deny` rules use
    `-j RETURN` in `KVMF_N_<h>` before the matching DNAT rule.
  - Same-port ranges omit the destination port (`--to-destination <ip>`);
    single guest ports use `--to-destination <ip>:<port>`; equal-length shifted
    ranges use `--to-destination <ip>:<g1>-<g2>/<h1>` (`baseport`).
  - IP ranges (`start-end`) are summarized to exact IPv4 CIDRs via
    `ipaddress.summarize_address_range`, avoiding `xt_iprange` kernel module
    dependencies.
- Mutating commands (`set`, `enable`, `disable`, `delete`, `rebuild`) reconcile
  live `iptables` rules immediately for currently running VMs without rebooting
  them, and support `--no-apply` and `--dry-run`. The tool never starts, stops
  or reboots VMs; it prints clear operator notices when a one-time libvirt
  daemon restart (for first-time hook registration) or guest DHCP renewal /
  reboot is needed.
- Generated `reconnect` hook paths never exit non-zero so a libvirt daemon
  restart cannot terminate running VMs.

## Preflight checks (fail fast with clear messages)

1. Root privilege (for mutating commands) and required binaries (`virsh`,
   `iptables`).
2. Libvirt version `>= 6.5.0` (required for `qemu.d/` and `network.d/`).
3. Kernel `net.ipv4.ip_forward == 1`.
4. Libvirt `firewall_backend` is not `nftables`: rejects both explicit
   `firewall_backend = "nftables"` in `/etc/libvirt/network.conf` and live
   `table ip libvirt_network` detected via `nft`, and checks active NAT network
   `LIBVIRT_FWI` presence.
5. Target libvirt network exists, is active, and uses `<forward mode='nat'/>`.
6. Target VM exists in libvirt, is attached to a NAT network, and has a
   deterministic static IP (libvirt DHCP host reservation for its MAC, static
   `kvm-vm` definition inside the NAT subnet and outside DHCP ranges, or
   explicit static `--guest-ip` outside DHCP ranges for unmanaged VMs). Dynamic
   DHCP-only VMs are rejected.
7. Port conflict detection: intra-VM overlap, cross-VM overlap across all
   enabled forward configs, and host local listening socket conflict via `ss`
   (overrideable with `--force-host-port`).
8. Per-rule `allow` / `deny` validation (mutually exclusive, IPv4 / CIDR /
   start-end range) and VM-level defaults.
9. Hook path safety (refuses symlinks and refuses to overwrite unmanaged hook
   files lacking the managed header).

## Test strategy

- **Unit tests** (`tests/test_forward_tool.py`): rule parsing, port/range and
  baseport DNAT generation, IP/CIDR/range summarization, conflict detection,
  `network.conf` + live `nft`/`iptables` backend checks, static vs dynamic IP
  classification, `sh -n` validation of generated POSIX hooks.
- **Offline integration tests** (`tests/test_forward_tool.py`): end-to-end CLI
  flows (`check`, `set`, overwrite, `list`, `show`, `status` drift/orphan
  detection, `disable`, `enable`, `rebuild`, `delete`, `--dry-run`,
  `--no-apply`, `--json`) using stub `virsh`/`iptables`/`nft`/`ss` commands,
  plus executing the generated `qemu.d` and `network.d` hooks against a mock
  `iptables` recorder.
- **Installer and smoke tests** (`tests/test_install_sh.py`, `tests/smoke.sh`):
  verify POSIX `install.sh` installs `kvm-vm-forward` and creates the forwards
  directory, and `smoke.sh` compiles and invokes `--help` / `--version`.
- **Real-host E2E**: manual acceptance documented in `docs/forward-nat.md` (not
  executed automatically in offline CI because it requires changing host
  `firewall_backend` and real `iptables`).

## Planned commits

1. `docs(plan): add design spec for kvm-vm-forward and NAT port exposure`
2. `feat(tools): add kvm-vm-forward for NAT VM port forwarding via libvirt hooks`
3. `test(forward): add unit and mocked hook integration tests for kvm-vm-forward`
4. `chore(install): install kvm-vm-forward and update installer and smoke checks`
5. `docs(networking): document NAT port exposure options and kvm-vm-forward guide`
