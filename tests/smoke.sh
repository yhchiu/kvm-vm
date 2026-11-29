#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
sh -n "$ROOT/install.sh"
python3 -m py_compile "$ROOT/kvm-vm" "$ROOT/tools/kvm-vm-bridge" "$ROOT/tools/kvm-vm-check" "$ROOT/tools/kvm-vm-forward" "$ROOT/tools/kvm-vm-nat-ip"
python3 -m py_compile "$ROOT/tests/macvtap_acceptance.py"
python3 -m py_compile "$ROOT/tests/console_acceptance.py" "$ROOT/tests/serial_auth_probe.py"
"$ROOT/kvm-vm" --help >/dev/null
"$ROOT/kvm-vm" reinstall --help >/dev/null
"$ROOT/kvm-vm" --version
"$ROOT/tools/kvm-vm-bridge" --help >/dev/null
"$ROOT/tools/kvm-vm-bridge" --version >/dev/null
"$ROOT/tools/kvm-vm-check" --help >/dev/null
"$ROOT/tools/kvm-vm-check" --version >/dev/null
"$ROOT/tools/kvm-vm-forward" --help >/dev/null
"$ROOT/tools/kvm-vm-forward" --version >/dev/null
"$ROOT/tools/kvm-vm-nat-ip" --help >/dev/null
"$ROOT/tools/kvm-vm-nat-ip" --version >/dev/null

if python3 -m pytest --version >/dev/null 2>&1; then
  python3 -m pytest "$ROOT/tests/test_unit.py" "$ROOT/tests/test_ip_conflict.py" "$ROOT/tests/test_restore_recovery_point.py" "$ROOT/tests/test_install_sh.py" "$ROOT/tests/test_kvm_vm_check.py" "$ROOT/tests/test_forward_tool.py" "$ROOT/tests/test_nat_ip_tool.py" "$ROOT/tests/test_monitor.py" "$ROOT/tests/test_status_disk_capacity.py" "$ROOT/tests/test_monitoring_identity.py" "$ROOT/tests/test_identity_cli.py" "$ROOT/tests/test_monitoring_resources.py" "$ROOT/tests/test_prometheus_exporter.py" "$ROOT/tests/test_monitoring_stack.py" "$ROOT/tests/test_central_monitoring.py" "$ROOT/tests/test_remote_monitoring.py" "$ROOT/tests/test_monitoring_inventory.py" "$ROOT/tests/test_monitoring_tenants.py" "$ROOT/tests/test_monitoring_registry.py" "$ROOT/tests/test_managed_writers.py" "$ROOT/tests/test_writer_diagnostics.py" "$ROOT/tests/test_tenant_security_contract.py" "$ROOT/tests/test_panel_monitoring.py" "$ROOT/tests/test_panel_query_ingress.py" "$ROOT/tests/test_bridge_tool.py" "$ROOT/tests/test_macvtap.py" "$ROOT/tests/test_console_password.py" "$ROOT/tests/test_macvtap_acceptance.py" "$ROOT/tests/test_serial_auth_probe.py" "$ROOT/tests/test_console_acceptance.py" -q
fi

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cat > "$tmp/key.pub" <<'KEY'
ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIK111111111111111111111111111111111111111 smoke@test
KEY
key_path="$tmp/key.pub"
# YAML paths are not converted by MSYS when passed to native Windows Python.
if command -v cygpath >/dev/null 2>&1; then
  key_path="$(cygpath -m "$key_path")"
fi

# Bridge example remains valid and uses br0.
sed "s#file:~/.ssh/id_ed25519.pub#file:$key_path#" \
  "$ROOT/examples/ubuntu24-web01.yaml" > "$tmp/bridge.yaml"
"$ROOT/kvm-vm" validate "$tmp/bridge.yaml" > "$tmp/bridge.out"
grep -q '^  mode: bridge$' "$tmp/bridge.out"
grep -q '^  bridge: br0$' "$tmp/bridge.out"

# Omitting both mode and bridge must normalize to bridge + br0.
cat > "$tmp/default.yaml" <<EOF2
version: 1
vm:
  name: defaultnet01
storage:
  image:
    distro: ubuntu24.04
network:
  ipv4:
    method: dhcp
cloud_init:
  ssh_authorized_keys:
    - file:$key_path
EOF2
"$ROOT/kvm-vm" validate "$tmp/default.yaml" > "$tmp/default.out"
grep -q '^  mode: bridge$' "$tmp/default.out"
grep -q '^  bridge: br0$' "$tmp/default.out"

# KVM_VM_BRIDGE overrides default bridge.
KVM_VM_BRIDGE="custombr9" "$ROOT/kvm-vm" validate "$tmp/default.yaml" > "$tmp/custombr.out"
grep -q '^  bridge: custombr9$' "$tmp/custombr.out"

# NAT example normalizes to the named libvirt virtual network. Validation is offline and
# intentionally does not require a running libvirt daemon; create/clone do runtime checks.
sed "s#file:~/.ssh/id_ed25519.pub#file:$key_path#" \
  "$ROOT/examples/ubuntu24-nat.yaml" > "$tmp/nat.yaml"
"$ROOT/kvm-vm" validate "$tmp/nat.yaml" > "$tmp/nat.out"
grep -q '^  mode: nat$' "$tmp/nat.out"
grep -q '^  libvirt_network: default$' "$tmp/nat.out"

# Reject an invalid network mode.
sed 's/mode: nat/mode: routed/' "$tmp/nat.yaml" > "$tmp/bad.yaml"
if "$ROOT/kvm-vm" validate "$tmp/bad.yaml" >/dev/null 2>&1; then
  echo "ERROR: invalid network mode unexpectedly validated" >&2
  exit 1
fi

echo "smoke: OK"
