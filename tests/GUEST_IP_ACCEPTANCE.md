# Guest IP companion: real KVM acceptance

Status: NOT RUN in the development container (no /dev/kvm or virsh).
Use a disposable local Linux KVM host, isolated bridge and a separate L2
endpoint for Macvtap, with DHCPv4, RA and DHCPv6, console access, and working
QGA. Do not use customer VMs or production IPs. Preserve commands, exit codes,
redacted guest network configuration, addresses/routes, seed SHA256 and XML.
Never include user-data passwords or SSH secrets in evidence.

| Scenario | Required result |
|---|---|
| Ubuntu 24/26 Netplan, Debian 12/13 ifupdown, AlmaLinux/Rocky 9/10 NetworkManager | Confirm actual backend; simple image supported or explicit rejection with no modification |
| Bridge and Macvtap | QGA identifies NIC by MAC, no Host-to-Guest SSH required |
| IPv4 static-to-static, static-to-DHCP, DHCP-to-static | Guest persistent config, runtime, YAML, seed consistent |
| IPv6 static-to-static, static-to-DHCPv6, DHCPv6-to-static | Validate DAD, link-local gateway, RA/SLAAC behavior and actual DHCP lease |
| Dual stack, change one family | Other family's persistent configuration retained and network recovers |
| IPv4/IPv6 Gateway and DNS | Correct default routes and external DNS resolution |
| Dry-run, cancellation, invalid family, duplicate IP, wrong MAC, unknown backend | No mutation; useful nonzero error for invalid requests |
| Config-only, VM off / QGA unavailable; no-seed-update | Correct YAML and seed policy; no direct guest mutation |
| Live seed media change, guest reboot, full stop/start | Same instance ID, unchanged user/meta data, new config on media; new addresses persist |
| Reinstall | New provisioning uses saved IP; destructive test only on disposable VM |
| Snapshot/checkpoint/active job | Operation refused before mutation |
| Inject guest apply/verify failure | Guest backup preserved, rollback attempted, YAML not changed |
| Inject YAML failure after guest success | Nonzero result, explicit partial-success warning; recover via retry/config-only |
| Inject live media eject/insert failure | Restore original seed/media or preserve recovery files, report incomplete recovery |
| Interrupt during mutation | Inspect actual state, lock and backups; no claim of atomicity |

Collect independent external connectivity results, `virsh dumpxml` live/inactive,
`kvm-vm-ip show --json`, guest `ip -j addr`, `ip -j route`, backend-native
persistent configuration, and mounted seed contents (network-config only).
Compare hash of `user-data` and `meta-data` before/after, without exposing their
contents. Record tool/kernel/libvirt/cloud-init versions and exact test commit.
