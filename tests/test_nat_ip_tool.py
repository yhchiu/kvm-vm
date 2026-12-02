"""Offline unit and stateful virsh integration tests for tools/kvm-vm-nat-ip."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, Optional

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/kvm-vm-nat-ip"


def load_tool():
    loader = importlib.machinery.SourceFileLoader("kvm_vm_nat_ip_mod", str(TOOL))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    loader.exec_module(mod)
    return mod


natip = load_tool()


# ---------------------------------------------------------------------------
# Pure unit tests
# ---------------------------------------------------------------------------

def test_run_turns_a_timeout_into_nat_error(monkeypatch):
    def boom(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=kwargs.get("timeout", 30))

    monkeypatch.setattr(natip.subprocess, "run", boom)
    with pytest.raises(natip.NatIpError, match="timed out"):
        natip.run(["virsh", "list"], timeout=5)


def test_lock_release_keeps_a_successful_result(tmp_path, monkeypatch):
    monkeypatch.setenv("KVM_VM_STATE_DIR", str(tmp_path))
    with natip.nat_ip_lock():
        (natip.state_dir() / ".lifecycle-lock" / "extra").write_text("held")
        result = "saved"
    assert result == "saved"
    assert (tmp_path / ".lifecycle-lock" / "extra").read_text() == "held"


def test_parse_ipv4_and_host_xml():
    ip = natip.parse_ipv4("192.168.122.50")
    assert str(ip) == "192.168.122.50"
    for bad in ("192.168.122.50/24", "2001:db8::1", "not-an-ip", ""):
        with pytest.raises(natip.NatIpError):
            natip.parse_ipv4(bad)

    h_named = natip.DhcpHostEntry(mac="52:54:00:aa:bb:01", ip=ip, name="web01")
    assert h_named.to_host_xml() == "<host mac='52:54:00:aa:bb:01' name='web01' ip='192.168.122.50'/>"
    h_anon = natip.DhcpHostEntry(mac="52:54:00:aa:bb:01", ip=ip, name=None)
    assert h_anon.to_host_xml() == "<host mac='52:54:00:aa:bb:01' ip='192.168.122.50'/>"

    with pytest.raises(natip.NatIpError):
        natip.validate_mac("invalid-mac")
    with pytest.raises(natip.NatIpError):
        natip.validate_vm_name("../bad")


def test_build_net_update_cmd_parent_index():
    single = natip.NatNetworkInfo(
        name="default", active=True, forward_mode="nat", bridge="virbr0",
        subnet=natip.ipaddress.IPv4Network("192.168.122.0/24"),
        gateway=natip.ipaddress.IPv4Address("192.168.122.1"),
        has_dhcp=True, ipv4_parent_index=0, ip_block_count=1,
        dhcp_ranges=[], dhcp_hosts=[],
    )
    cmd1 = natip.build_net_update_cmd(single, "add", "<host mac='52:54:00:aa:bb:01' name='web01' ip='192.168.122.50'/>")
    assert "--parent-index" not in cmd1
    assert "--live" in cmd1 and "--config" in cmd1

    dual = natip.NatNetworkInfo(
        name="dualnet", active=True, forward_mode="nat", bridge="virbr2",
        subnet=natip.ipaddress.IPv4Network("192.168.123.0/24"),
        gateway=natip.ipaddress.IPv4Address("192.168.123.1"),
        has_dhcp=True, ipv4_parent_index=1, ip_block_count=2,
        dhcp_ranges=[], dhcp_hosts=[],
    )
    cmd2 = natip.build_net_update_cmd(dual, "add", "<host mac='52:54:00:aa:bb:01' name='web01' ip='192.168.123.50'/>")
    assert cmd2[-2:] == ["--parent-index", "1"]


# ---------------------------------------------------------------------------
# Stateful mocked virsh integration harness
# ---------------------------------------------------------------------------

MOCK_VIRSH = r'''#!/usr/bin/env python3
import json, os, sys
import xml.etree.ElementTree as ET
from pathlib import Path

state_path = Path(os.environ["MOCK_VIRSH_STATE"])
log_path = Path(os.environ["MOCK_VIRSH_LOG"])
state = json.loads(state_path.read_text())

args = sys.argv[1:]
if len(args) >= 2 and args[0] == "-c":
    args = args[2:]
sub = args[0]

def save():
    state_path.write_text(json.dumps(state, indent=2))

if sub == "net-list":
    for name in sorted(state["networks"]):
        print(name)
    sys.exit(0)
if sub == "list":
    for name in sorted(state["vms"]):
        print(name)
    sys.exit(0)
if sub == "net-info":
    net = state["networks"].get(args[1])
    if not net:
        sys.stderr.write("Network not found\n")
        sys.exit(1)
    print(f"Name:           {args[1]}")
    print(f"Active:         {'yes' if net['active'] else 'no'}")
    sys.exit(0)
if sub == "net-dumpxml":
    net = state["networks"].get(args[1])
    if not net:
        sys.exit(1)
    print(net["xml"])
    sys.exit(0)
if sub == "net-dhcp-leases":
    for line in state.get("leases", {}).get(args[1], []):
        print(line)
    sys.exit(0)
if sub == "domstate":
    vm = state["vms"].get(args[1])
    if not vm:
        sys.stderr.write("Domain not found\n")
        sys.exit(1)
    print(vm["state"])
    sys.exit(0)
if sub == "dumpxml":
    vm = state["vms"].get(args[1])
    if not vm:
        sys.exit(1)
    print(vm["xml"])
    sys.exit(0)
if sub == "net-update":
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(" ".join(args) + "\n")
    net_name, action, section, xml_frag = args[1], args[2], args[3], args[4]
    if section != "ip-dhcp-host":
        sys.exit(2)
    net = state["networks"].get(net_name)
    if not net:
        sys.exit(1)
    root = ET.fromstring(net["xml"])
    parent_idx = None
    if "--parent-index" in args:
        parent_idx = int(args[args.index("--parent-index") + 1])
    ip_els = root.findall("ip")
    target_ip_el = ip_els[parent_idx] if parent_idx is not None else next(
        (el for el in ip_els if el.attrib.get("family", "ipv4") == "ipv4"), None
    )
    dhcp = target_ip_el.find("dhcp")
    new_host = ET.fromstring(xml_frag)
    mac = new_host.attrib["mac"].lower()
    if action == "add":
        dhcp.append(new_host)
    elif action == "modify":
        replaced = False
        for old in list(dhcp.findall("host")):
            if old.attrib.get("mac", "").lower() == mac:
                dhcp.remove(old)
                dhcp.append(new_host)
                replaced = True
                break
        if not replaced:
            sys.stderr.write("no matching host\n")
            sys.exit(1)
    elif action == "delete":
        removed = False
        for old in list(dhcp.findall("host")):
            if old.attrib.get("mac", "").lower() == mac:
                dhcp.remove(old)
                removed = True
                break
        if not removed:
            sys.stderr.write("no matching host\n")
            sys.exit(1)
    net["xml"] = ET.tostring(root, encoding="unicode")
    save()
    sys.exit(0)

sys.exit(1)
'''


DEFAULT_NET_XML = """<network>
  <name>default</name>
  <forward mode='nat'/>
  <bridge name='virbr0' stp='on' delay='0'/>
  <ip address='192.168.122.1' netmask='255.255.255.0'>
    <dhcp>
      <range start='192.168.122.100' end='192.168.122.254'/>
      <host mac='52:54:00:aa:bb:01' name='web01' ip='192.168.122.50'/>
      <host mac='52:54:00:aa:bb:90' name='deleted01' ip='192.168.122.90'/>
    </dhcp>
  </ip>
</network>"""

DUAL_NET_XML = """<network>
  <name>dualnet</name>
  <forward mode='nat'/>
  <bridge name='virbr2' stp='on' delay='0'/>
  <ip family='ipv6' address='fd00:123::1' prefix='64'/>
  <ip address='192.168.123.1' prefix='24'>
    <dhcp>
      <range start='192.168.123.100' end='192.168.123.200'/>
    </dhcp>
  </ip>
</network>"""


def vm_xml(name: str, mac: str, network: str = "default") -> str:
    return f"""<domain type='kvm'>
  <name>{name}</name>
  <devices>
    <interface type='network'>
      <mac address='{mac}'/>
      <source network='{network}'/>
    </interface>
  </devices>
</domain>"""


@pytest.fixture
def nat_harness(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    virsh_bin = bin_dir / "virsh"
    virsh_bin.write_text(MOCK_VIRSH, encoding="utf-8")
    virsh_bin.chmod(0o755)

    virsh_state = tmp_path / "virsh_state.json"
    virsh_log = tmp_path / "virsh.log"
    def_dir = tmp_path / "definitions"
    fwd_dir = tmp_path / "forwards"
    def_dir.mkdir()
    fwd_dir.mkdir()

    virsh_state.write_text(json.dumps({
        "networks": {
            "default": {"active": True, "xml": DEFAULT_NET_XML},
            "dualnet": {"active": True, "xml": DUAL_NET_XML},
            "opennet": {"active": True, "xml": "<network><name>opennet</name><forward mode='open'/><bridge name='virbr3'/><ip address='10.1.0.1' netmask='255.255.255.0'/></network>"},
            "nodhcp": {"active": True, "xml": "<network><name>nodhcp</name><forward mode='nat'/><bridge name='virbr4'/><ip address='10.2.0.1' netmask='255.255.255.0'/></network>"},
            "inactive_nat": {"active": False, "xml": "<network><name>inactive_nat</name><forward mode='nat'/><bridge name='virbr5'/><ip address='10.3.0.1' netmask='255.255.255.0'><dhcp><range start='10.3.0.10' end='10.3.0.20'/></dhcp></ip></network>"},
        },
        "vms": {
            "web01": {"state": "running", "xml": vm_xml("web01", "52:54:00:aa:bb:01")},
            "dyn01": {"state": "running", "xml": vm_xml("dyn01", "52:54:00:aa:bb:02")},
            "off01": {"state": "shut off", "xml": vm_xml("off01", "52:54:00:aa:bb:03")},
            "static01": {"state": "running", "xml": vm_xml("static01", "52:54:00:aa:bb:04")},
            "dual01": {"state": "running", "xml": vm_xml("dual01", "52:54:00:aa:bb:05", "dualnet")},
            "br01": {"state": "running", "xml": "<domain type='kvm'><name>br01</name><devices><interface type='bridge'><mac address='52:54:00:aa:bb:06'/><source bridge='br0'/></interface></devices></domain>"},
        },
        "leases": {
            "default": [
                "2026-11-29 10:00:00  52:54:00:aa:bb:01  ipv4  192.168.122.50/24  web01",
                "2026-11-29 10:00:00  52:54:00:aa:bb:02  ipv4  192.168.122.137/24  dyn01",
                "2026-11-29 10:00:00  52:54:00:aa:bb:77  ipv4  192.168.122.140/24  other",
            ],
            "dualnet": [
                "2026-11-29 10:00:00  52:54:00:aa:bb:05  ipv4  192.168.123.110/24  dual01",
            ],
        },
    }), encoding="utf-8")

    (def_dir / "static01.yaml").write_text(yaml.safe_dump({
        "version": 1,
        "vm": {"name": "static01"},
        "network": {"mode": "nat", "libvirt_network": "default", "ipv4": {"method": "static", "address": "192.168.122.60/24"}},
    }), encoding="utf-8")

    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        "MOCK_VIRSH_STATE": str(virsh_state),
        "MOCK_VIRSH_LOG": str(virsh_log),
        "KVM_VM_DEF_DIR": str(def_dir),
        "KVM_VM_FORWARD_DIR": str(fwd_dir),
        "KVM_VM_STATE_DIR": str(tmp_path / "state"),
        "KVM_VM_NAT_IP_SKIP_ROOT_CHECK": "1",
    }

    def run_cli(*cli_args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(TOOL), *cli_args],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )

    return {
        "run": run_cli,
        "virsh_state": virsh_state,
        "virsh_log": virsh_log,
        "def_dir": def_dir,
        "fwd_dir": fwd_dir,
    }


def test_pin_from_lease_modify_unpin_and_orphan_cleanup(nat_harness):
    run = nat_harness["run"]

    # 1. Dry-run makes no mutation
    dr = run("pin", "dyn01", "--from-lease", "--dry-run")
    assert dr.returncode == 0, dr.stdout + dr.stderr
    assert "Dry run" in dr.stdout
    assert not nat_harness["virsh_log"].exists()

    # 2. Pin running VM in-place using its live lease -> zero reboot notice
    r1 = run("pin", "dyn01", "--from-lease")
    assert r1.returncode == 0, r1.stdout + r1.stderr
    assert "192.168.122.137" in r1.stdout
    assert "no DHCP renewal or VM reboot is needed" in r1.stdout
    sh = json.loads(run("show", "dyn01", "--json").stdout)
    assert sh["ip_mode"] == "pinned"
    assert sh["configured_ip"] == "192.168.122.137"
    assert sh["lease_matches_configured"] is True

    # 3. Idempotent re-pin to same IP -> no-op
    r_same = run("pin", "dyn01", "--ip", "192.168.122.137")
    assert r_same.returncode == 0 and "no changes needed" in r_same.stdout

    # 4. Change running VM to a different IP -> modify + notice (never reboots VM)
    r_mod = run("pin", "dyn01", "--ip", "192.168.122.55")
    assert r_mod.returncode == 0, r_mod.stdout + r_mod.stderr
    assert "Updated VM 'dyn01'" in r_mod.stdout
    assert "does not reboot VMs automatically" in r_mod.stdout
    chk = json.loads(run("check", "dyn01", "--json").stdout)
    assert chk["ok"] is True
    assert any(c["name"] == "lease_sync" and c["status"] == "WARN" for c in chk["checks"])

    # 5. Shut-off VM pin prints next-start notice
    r_off = run("pin", "off01", "--ip", "192.168.122.56")
    assert r_off.returncode == 0 and "does not start VMs" in r_off.stdout

    # 6. Dual-stack NAT network passes --parent-index 1
    r_dual = run("pin", "dual01", "--from-lease")
    assert r_dual.returncode == 0, r_dual.stdout + r_dual.stderr
    assert "--parent-index 1" in nat_harness["virsh_log"].read_text(encoding="utf-8")

    # 7. List across all networks shows pinned, static, dynamic, and orphan
    lst = json.loads(run("list", "--all-networks", "--json").stdout)["entries"]
    by_key = {(row["network"], row["vm"]): row for row in lst}
    assert by_key[("default", "web01")]["ip_mode"] == "pinned"
    assert by_key[("default", "dyn01")]["ip_mode"] == "pinned"
    assert by_key[("default", "static01")]["ip_mode"] == "static"
    assert by_key[("default", "deleted01")]["ip_mode"] == "orphan"
    assert by_key[("dualnet", "dual01")]["ip_mode"] == "pinned"

    # 8. Unpin refuses non-interactive without --yes, succeeds with --yes
    assert run("unpin", "dyn01").returncode == 1
    r_unpin = run("unpin", "dyn01", "--yes")
    assert r_unpin.returncode == 0, r_unpin.stdout + r_unpin.stderr
    assert "now uses dynamic DHCP" in r_unpin.stdout
    assert json.loads(run("show", "dyn01", "--json").stdout)["ip_mode"] == "dynamic"

    # 9. Orphan reservation cleanup for deleted VM
    r_orph = run("unpin", "deleted01", "--yes")
    assert r_orph.returncode == 0 and "orphaned DHCP reservation" in r_orph.stdout


def test_validation_and_forward_cross_protection(nat_harness):
    run = nat_harness["run"]
    fwd_dir = nat_harness["fwd_dir"]

    # Active kvm-vm-forward rule for web01 (192.168.122.50)
    (fwd_dir / "web01.yaml").write_text(yaml.safe_dump({
        "version": 1, "vm": "web01", "enabled": True, "network": "default",
        "bridge": "virbr0", "guest_ip": "192.168.122.50",
        "rules": [{"protocol": "tcp", "host_port": "443", "guest_port": "443"}],
    }), encoding="utf-8")

    # Unpinning web01 while forward is enabled fails by default
    r_blk_unpin = run("unpin", "web01", "--yes")
    assert r_blk_unpin.returncode == 1 and "active port-forwarding rules" in r_blk_unpin.stderr

    # Changing web01 pinned IP while forward is enabled fails by default, succeeds with --force
    r_blk_mod = run("pin", "web01", "--ip", "192.168.122.59")
    assert r_blk_mod.returncode == 1 and "would break forwarding" in r_blk_mod.stderr
    r_force_mod = run("pin", "web01", "--ip", "192.168.122.59", "--force")
    assert r_force_mod.returncode == 0 and "[WARN]" in r_force_mod.stdout

    # check now flags forward_consistency mismatch (forward expects .50, VM is pinned to .59)
    chk = json.loads(run("check", "web01", "--json").stdout)
    assert chk["ok"] is False
    assert any(c["name"] == "forward_consistency" and c["status"] == "FAIL" for c in chk["checks"])

    # Invalid IPs / collisions / unsupported topologies
    assert run("pin", "dyn01", "--ip", "10.0.0.5").returncode == 1           # outside subnet
    assert run("pin", "dyn01", "--ip", "192.168.122.1").returncode == 1      # gateway
    assert run("pin", "dyn01", "--ip", "192.168.122.255").returncode == 1    # broadcast
    assert run("pin", "dyn01", "--ip", "192.168.122.59").returncode == 1     # reserved by web01
    assert run("pin", "dyn01", "--ip", "192.168.122.50").returncode == 1     # claimed in web01 forward yaml
    assert run("pin", "dyn01", "--ip", "192.168.122.140").returncode == 1    # leased to another MAC
    assert run("pin", "dyn01", "--ip", "192.168.122.140", "--force").returncode == 0
    assert run("pin", "off01", "--from-lease").returncode == 1               # shut-off VM has no lease
    assert run("pin", "br01", "--ip", "192.168.122.70").returncode == 1      # bridge VM rejected
    assert run("pin", "static01", "--ip", "192.168.122.71").returncode == 1  # conflicts with static def .60
    assert run("check", "--network", "opennet").returncode == 1
    assert run("check", "--network", "nodhcp").returncode == 1
    assert run("check", "--network", "inactive_nat").returncode == 1
