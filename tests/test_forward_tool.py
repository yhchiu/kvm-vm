"""Offline unit and mocked integration tests for tools/kvm-vm-forward."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/kvm-vm-forward"


def load_tool():
    loader = importlib.machinery.SourceFileLoader("kvm_vm_forward_mod", str(TOOL))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    loader.exec_module(mod)
    return mod


fwd = load_tool()


# ---------------------------------------------------------------------------
# Pure unit tests (parsing, rules, conflicts, normalization, hook rendering)
# ---------------------------------------------------------------------------

def test_run_turns_a_timeout_into_forward_error(monkeypatch):
    def boom(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=kwargs.get("timeout", 30))

    monkeypatch.setattr(fwd.subprocess, "run", boom)
    with pytest.raises(fwd.ForwardError, match="timed out"):
        fwd.run(["systemctl", "is-active", "firewalld"], timeout=5)


def test_firewall_check_warns_when_systemctl_times_out(monkeypatch):
    monkeypatch.setattr(fwd.shutil, "which", lambda name: "/bin/systemctl")

    def boom(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=5)

    monkeypatch.setattr(fwd.subprocess, "run", boom)
    items = fwd.check_host_firewall_coexistence()
    assert [item.status for item in items] == ["WARN", "WARN", "WARN"]
    assert all("unknown" in item.message for item in items)


def test_lock_release_keeps_a_successful_result(tmp_path, monkeypatch):
    monkeypatch.setenv("KVM_VM_STATE_DIR", str(tmp_path))
    with fwd.forward_lock():
        (fwd.state_dir() / ".lifecycle-lock" / "extra").write_text("held")
        result = "saved"
    assert result == "saved"
    assert (tmp_path / ".lifecycle-lock" / "extra").read_text() == "held"


def test_parse_port_range_and_mapping():
    p80 = fwd.parse_port_range(80)
    assert p80.start == 80 and p80.end == 80 and p80.is_single
    assert p80.to_yaml_str() == "80"
    assert p80.to_iptables_dport() == "80"

    r1 = fwd.parse_port_range("8000-8010")
    assert r1.start == 8000 and r1.end == 8010 and r1.width == 11
    assert r1.to_yaml_str() == "8000-8010"
    assert r1.to_iptables_dport() == "8000:8010"
    assert fwd.parse_port_range("8000:8010") == r1

    # Same-port preserves port by omitting :port
    assert fwd.dnat_destination("192.168.122.50", p80, p80) == "192.168.122.50"
    assert fwd.dnat_destination("192.168.122.50", r1, r1) == "192.168.122.50"
    # Single port remapping
    assert fwd.dnat_destination("192.168.122.50", fwd.parse_port_range(8080), p80) == "192.168.122.50:80"
    # Range to single port
    assert fwd.dnat_destination("192.168.122.50", r1, p80) == "192.168.122.50:80"
    # Equal-width shifted range -> baseport syntax
    r2 = fwd.parse_port_range("9000-9010")
    fwd.validate_port_mapping(r1, r2)
    assert fwd.dnat_destination("192.168.122.50", r1, r2) == "192.168.122.50:9000-9010/8000"

    for bad in (0, 65536, "70000", "8010-8000", "abc", True, ""):
        with pytest.raises(fwd.ForwardError):
            fwd.parse_port_range(bad)

    with pytest.raises(fwd.ForwardError):
        fwd.validate_port_mapping(p80, r1)
    with pytest.raises(fwd.ForwardError):
        fwd.validate_port_mapping(r1, fwd.parse_port_range("9000-9005"))


def test_parse_ip_selector_and_range_summarization():
    canon, cidrs = fwd.parse_ip_selector_list(
        ["203.0.113.10", "198.51.100.0/24", "192.0.2.10-192.0.2.13"],
        field_name="allow",
    )
    assert canon == ["203.0.113.10", "198.51.100.0/24", "192.0.2.10-192.0.2.13"]
    assert cidrs == ["192.0.2.10/31", "192.0.2.12/31", "198.51.100.0/24", "203.0.113.10/32"]

    # Splitting inside list strings works too
    canon2, _ = fwd.parse_ip_selector_list(["203.0.113.10;203.0.113.11"], field_name="allow")
    assert canon2 == ["203.0.113.10", "203.0.113.11"]

    for bad in ("2001:db8::1", "198.51.100.5/24", "192.0.2.20-192.0.2.10", "not-an-ip", "192.0.2.1-"):
        with pytest.raises(fwd.ForwardError):
            fwd.parse_ip_selector(bad)


def test_parse_cli_rule_spec_and_defaults():
    # both expands to tcp and udp
    rules = fwd.parse_cli_rule_spec("both:53")
    assert [(r.protocol, r.host_port.start, r.guest_port.start) for r in rules] == [
        ("tcp", 53, 53),
        ("udp", 53, 53),
    ]

    # Per-rule allow overrides VM default deny; access=all clears VM default allow
    r_allow = fwd.parse_cli_rule_spec(
        "tcp:2222:22,allow=203.0.113.10;198.51.100.10-198.51.100.11,comment=ssh admin",
        default_deny=["192.0.2.0/24"],
    )[0]
    assert r_allow.allow == ["203.0.113.10", "198.51.100.10-198.51.100.11"]
    assert r_allow.deny == []
    assert r_allow.comment == "ssh admin"

    r_open = fwd.parse_cli_rule_spec("tcp:443,access=all", default_allow=["203.0.113.10"])[0]
    assert r_open.allow == [] and r_open.deny == []

    r_inherit = fwd.parse_cli_rule_spec("tcp:8080:80", default_allow=["203.0.113.10"])[0]
    assert r_inherit.allow == ["203.0.113.10"]

    with pytest.raises(fwd.ForwardError):
        fwd.parse_cli_rule_spec("tcp:80,allow=203.0.113.10,deny=198.51.100.1")
    with pytest.raises(fwd.ForwardError):
        fwd.parse_cli_rule_spec("icmp:80")
    with pytest.raises(fwd.ForwardError):
        fwd.parse_cli_rule_spec("tcp:80,bogus=1")


def test_build_vm_iptables_rules_ordering_and_semantics():
    cfg = fwd.VMForwardConfig(
        vm="web01",
        enabled=True,
        network="default",
        bridge="virbr0",
        guest_ip="192.168.122.50",
        rules=[
            fwd.ForwardRule(
                protocol="tcp",
                host_port=fwd.parse_port_range(2222),
                guest_port=fwd.parse_port_range(22),
                allow=["203.0.113.10"],
            ),
            fwd.ForwardRule(
                protocol="tcp",
                host_port=fwd.parse_port_range("8000-8010"),
                guest_port=fwd.parse_port_range("8000-8010"),
                listen_ip="203.0.113.5",
                interface="eth0",
                deny=["198.51.100.0/24"],
            ),
        ],
    )
    nat_rules, flt_rules = fwd.build_vm_iptables_rules(cfg)

    # Rule 1 (allow): --dport must appear immediately after -p tcp and BEFORE -m addrtype
    assert nat_rules[0] == [
        "-s", "203.0.113.10/32", "!", "-i", "virbr0",
        "-p", "tcp", "--dport", "2222",
        "-m", "addrtype", "--dst-type", "LOCAL",
        "-j", "DNAT", "--to-destination", "192.168.122.50:22",
    ]
    # Rule 2 (deny): RETURN comes before DNAT, explicit listen_ip omits addrtype
    assert nat_rules[1] == [
        "-s", "198.51.100.0/24", "-d", "203.0.113.5/32", "-i", "eth0",
        "-p", "tcp", "--dport", "8000:8010", "-j", "RETURN",
    ]
    assert nat_rules[2] == [
        "-d", "203.0.113.5/32", "-i", "eth0",
        "-p", "tcp", "--dport", "8000:8010",
        "-j", "DNAT", "--to-destination", "192.168.122.50",
    ]
    # Filter rules require a DNATed flow. iptables 1.8.9 has no --ctstatus DNAT.
    assert "--ctstatus" not in flt_rules[0]
    assert flt_rules[0].count("--ctstate") == 2
    assert "DNAT" in flt_rules[0]
    assert "--dport" in flt_rules[1] and "8000:8010" in flt_rules[1]


def test_normalize_ipt_rule_line_handles_iptables_save_quirks():
    expected = (
        "-A KVMF_F_12345678 -s 203.0.113.10/32 -d 192.168.122.50/32 ! -i virbr0 -o virbr0 "
        "-p tcp --dport 22 -m conntrack --ctstate NEW,ESTABLISHED,RELATED -m conntrack --ctstate DNAT -j ACCEPT"
    )
    # Real iptables -S inserts `-m tcp` and reorders ctstate flags
    live = (
        "-A KVMF_F_12345678 -s 203.0.113.10/32 -d 192.168.122.50/32 ! -i virbr0 -o virbr0 "
        "-p tcp -m tcp --dport 22 -m conntrack --ctstate RELATED,ESTABLISHED,NEW -m conntrack --ctstate DNAT -j ACCEPT"
    )
    assert fwd._normalize_ipt_rule_line(expected) == fwd._normalize_ipt_rule_line(live)


def test_revert_saved_forward_removes_a_new_config(tmp_path, monkeypatch):
    monkeypatch.setenv("KVM_VM_FORWARD_DIR", str(tmp_path / "forwards"))
    monkeypatch.setenv("KVM_VM_FORWARD_HOOK_DIR", str(tmp_path / "hooks"))
    cfg = fwd.VMForwardConfig(
        vm="web", enabled=True, network="default", bridge="virbr0", guest_ip="192.168.122.2",
        rules=[fwd.ForwardRule("tcp", fwd.parse_port_range(2222), fwd.parse_port_range(22))],
    )
    path = fwd.save_vm_config(cfg)
    configs = {"web": cfg}
    fwd.sync_hook_files(configs)
    assert path.is_file()
    fwd.revert_saved_forward("web", path, None, configs)
    assert not path.exists()
    assert "web" not in configs
    assert not (tmp_path / "hooks" / "qemu.d" / "kvm-vm-forward").exists()


def test_rule_conflict_matrix():
    r_tcp80 = fwd.ForwardRule("tcp", fwd.parse_port_range(80), fwd.parse_port_range(80))
    r_udp80 = fwd.ForwardRule("udp", fwd.parse_port_range(80), fwd.parse_port_range(80))
    r_range = fwd.ForwardRule("tcp", fwd.parse_port_range("75-85"), fwd.parse_port_range("75-85"))
    r_ip1 = fwd.ForwardRule("tcp", fwd.parse_port_range(80), fwd.parse_port_range(80), listen_ip="203.0.113.1")
    r_ip2 = fwd.ForwardRule("tcp", fwd.parse_port_range(80), fwd.parse_port_range(80), listen_ip="203.0.113.2")

    assert not fwd.rules_conflict(r_tcp80, r_udp80)
    assert fwd.rules_conflict(r_tcp80, r_range)
    assert fwd.rules_conflict(r_tcp80, r_ip1)  # wildcard overlaps explicit IP
    assert not fwd.rules_conflict(r_ip1, r_ip2)


def test_ss_parsing_and_host_listener_conflicts():
    assert fwd.parse_ss_local_endpoint("0.0.0.0:22") == ("0.0.0.0", 22)
    assert fwd.parse_ss_local_endpoint("*:443") == ("*", 443)
    assert fwd.parse_ss_local_endpoint("[::]:22") == ("::", 22)
    assert fwd.parse_ss_local_endpoint("[::ffff:203.0.113.10]:8443") == ("203.0.113.10", 8443)
    assert fwd.parse_ss_local_endpoint("0.0.0.0%eth0:80") == ("0.0.0.0", 80)

    gw = fwd.ipaddress.IPv4Address("192.168.122.1")
    assert not fwd.host_listener_conflicts("127.0.0.1", None, gw)
    assert not fwd.host_listener_conflicts("::1", None, gw)
    assert not fwd.host_listener_conflicts("192.168.122.1", None, gw)  # dnsmasq on virbr0
    assert fwd.host_listener_conflicts("0.0.0.0", "203.0.113.10", gw)
    assert not fwd.host_listener_conflicts("203.0.113.20", "203.0.113.10", gw)
    assert fwd.host_listener_conflicts("203.0.113.10", "203.0.113.10", gw)


def test_parse_network_conf_backend(tmp_path):
    conf = tmp_path / "network.conf"
    conf.write_text("# firewall_backend = \"nftables\"\n", encoding="utf-8")
    assert fwd.parse_network_conf_backend(conf) is None
    conf.write_text("firewall_backend = \"nftables\" # comment\n", encoding="utf-8")
    assert fwd.parse_network_conf_backend(conf) == "nftables"
    conf.write_text("firewall_backend = \"iptables\"\n", encoding="utf-8")
    assert fwd.parse_network_conf_backend(conf) == "iptables"


def test_generated_hooks_are_valid_posix_sh(tmp_path):
    cfg = fwd.VMForwardConfig(
        vm="web01",
        enabled=True,
        network="default",
        bridge="virbr0",
        guest_ip="192.168.122.50",
        rules=[
            fwd.ForwardRule("tcp", fwd.parse_port_range(443), fwd.parse_port_range(443)),
            fwd.ForwardRule("udp", fwd.parse_port_range("6000-6010"), fwd.parse_port_range("6000-6010"), deny=["198.51.100.0/24"]),
        ],
    )
    q_script = tmp_path / "qemu_hook.sh"
    n_script = tmp_path / "net_hook.sh"
    q_script.write_text(fwd.render_qemu_hook({"web01": cfg}), encoding="utf-8")
    n_script.write_text(fwd.render_network_hook({"web01": cfg}), encoding="utf-8")

    for script in (q_script, n_script):
        res = subprocess.run(["sh", "-n", str(script)], capture_output=True, text=True)
        assert res.returncode == 0, res.stderr
        assert fwd.MANAGED_HEADER in script.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Mocked stateful integration harness (virsh + iptables + nft + ss + ip)
# ---------------------------------------------------------------------------

MOCK_IPTABLES = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

state_path = Path(os.environ["MOCK_IPT_STATE"])
if os.environ.get("MOCK_IPT_FAIL") == "1":
    sys.stderr.write("simulated iptables failure\n")
    sys.exit(1)

if state_path.exists():
    state = json.loads(state_path.read_text())
else:
    state = {
        "nat": {"PREROUTING": []},
        "filter": {"FORWARD": ["-j LIBVIRT_FWI"], "LIBVIRT_FWI": ["-o virbr0 -j REJECT"]},
    }

args = [a for a in sys.argv[1:] if a != "-w"]
table = "filter"
if len(args) >= 2 and args[0] == "-t":
    table = args[1]
    args = args[2:]

t = state.setdefault(table, {})
cmd = args[0]

def save():
    state_path.write_text(json.dumps(state, indent=2))

def fmt_rule(rule_args):
    # Mimic real iptables -S inserting -m tcp / -m udp
    out = []
    i = 0
    while i < len(rule_args):
        tok = rule_args[i]
        out.append(tok)
        if tok == "-p" and i + 1 < len(rule_args) and rule_args[i + 1] in ("tcp", "udp"):
            proto = rule_args[i + 1]
            out.append(proto)
            out.extend(["-m", proto])
            i += 2
            continue
        i += 1
    return " ".join(out)

if cmd == "-N":
    ch = args[1]
    if ch in t:
        sys.stderr.write("iptables: Chain already exists.\n")
        sys.exit(1)
    t[ch] = []
    save()
elif cmd == "-F":
    ch = args[1]
    if ch not in t:
        sys.exit(1)
    t[ch] = []
    save()
elif cmd == "-X":
    ch = args[1]
    if ch not in t or t[ch]:
        sys.exit(1)
    del t[ch]
    save()
elif cmd == "-A":
    ch = args[1]
    if ch not in t:
        sys.exit(1)
    t[ch].append(fmt_rule(args[2:]))
    save()
elif cmd == "-I":
    ch = args[1]
    if ch not in t:
        sys.exit(1)
    if len(args) >= 3 and args[2].isdigit():
        pos = max(0, int(args[2]) - 1)
        rule = fmt_rule(args[3:])
    else:
        pos = 0
        rule = fmt_rule(args[2:])
    t[ch].insert(pos, rule)
    save()
elif cmd == "-D":
    ch = args[1]
    rule = fmt_rule(args[2:])
    if ch not in t or rule not in t[ch]:
        sys.exit(1)
    t[ch].remove(rule)
    save()
elif cmd == "-C":
    ch = args[1]
    rule = fmt_rule(args[2:])
    if ch not in t or rule not in t[ch]:
        sys.exit(1)
elif cmd == "-L":
    ch = args[1]
    if ch not in t:
        sys.exit(1)
elif cmd == "-S":
    if len(args) == 1:
        for ch, rules in t.items():
            if ch not in ("PREROUTING", "FORWARD", "INPUT", "OUTPUT", "POSTROUTING"):
                print(f"-N {ch}")
            for r in rules:
                print(f"-A {ch} {r}")
    else:
        ch = args[1]
        if ch not in t:
            sys.stderr.write("iptables: No chain/target/match by that name.\n")
            sys.exit(1)
        if ch not in ("PREROUTING", "FORWARD", "INPUT", "OUTPUT", "POSTROUTING"):
            print(f"-N {ch}")
        for r in t[ch]:
            print(f"-A {ch} {r}")
else:
    sys.stderr.write(f"unsupported mock cmd: {cmd}\n")
    sys.exit(2)
'''

MOCK_VIRSH = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

cfg = json.loads(Path(os.environ["MOCK_VIRSH_STATE"]).read_text())
args = sys.argv[1:]
if args == ["--version"]:
    print(cfg.get("version", "11.0.0"))
    sys.exit(0)
if len(args) >= 2 and args[0] == "-c":
    args = args[2:]
sub = args[0]

if sub == "net-info":
    net = cfg["networks"].get(args[1])
    if not net:
        sys.stderr.write("Network not found\n")
        sys.exit(1)
    print(f"Name:           {args[1]}")
    print(f"Active:         {'yes' if net['active'] else 'no'}")
    sys.exit(0)
if sub == "net-dumpxml":
    net = cfg["networks"].get(args[1])
    if not net:
        sys.exit(1)
    print(net["xml"])
    sys.exit(0)
if sub == "net-dhcp-leases":
    for line in cfg.get("leases", {}).get(args[1], []):
        print(line)
    sys.exit(0)
if sub == "domstate":
    vm = cfg["vms"].get(args[1])
    if not vm:
        sys.stderr.write("Domain not found\n")
        sys.exit(1)
    print(vm["state"])
    sys.exit(0)
if sub == "dumpxml":
    vm = cfg["vms"].get(args[1])
    if not vm:
        sys.exit(1)
    print(vm["xml"])
    sys.exit(0)
sys.exit(1)
'''

MOCK_NFT = r'''#!/usr/bin/env python3
import os, sys
if os.environ.get("MOCK_NFT_HAS_LIBVIRT") == "1":
    print("table ip libvirt_network { chain guest_input { oif \"virbr0\" counter reject } }")
    sys.exit(0)
sys.stderr.write("Error: No such file or directory\n")
sys.exit(1)
'''

MOCK_SS = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
data = json.loads(Path(os.environ["MOCK_SS_STATE"]).read_text())
proto = "tcp" if "-t" in sys.argv else "udp"
for line in data.get(proto, []):
    print(line)
'''

MOCK_IP = r'''#!/usr/bin/env python3
import json
print(json.dumps([
    {"ifname": "eth0", "addr_info": [{"local": "203.0.113.5"}, {"local": "203.0.113.6"}]}
]))
'''


DEFAULT_NET_XML = """<network>
  <name>default</name>
  <forward mode='nat'/>
  <bridge name='virbr0' stp='on' delay='0'/>
  <ip address='192.168.122.1' netmask='255.255.255.0'>
    <dhcp>
      <range start='192.168.122.100' end='192.168.122.254'/>
      <host mac='52:54:00:aa:bb:01' name='web01' ip='192.168.122.50'/>
      <host mac='52:54:00:aa:bb:02' name='web02' ip='192.168.122.51'/>
      <host mac='52:54:00:aa:bb:03' name='off01' ip='192.168.122.52'/>
    </dhcp>
  </ip>
</network>"""


def make_vm_xml(name: str, mac: str, network: str = "default") -> str:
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
def env_harness(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (
        ("iptables", MOCK_IPTABLES),
        ("virsh", MOCK_VIRSH),
        ("nft", MOCK_NFT),
        ("ss", MOCK_SS),
        ("ip", MOCK_IP),
    ):
        p = bin_dir / name
        p.write_text(body, encoding="utf-8")
        p.chmod(0o755)

    # Keep essential POSIX utilities available for executing generated sh hooks
    sys_path = os.environ.get("PATH", "/usr/bin:/bin")

    ipt_state = tmp_path / "ipt_state.json"
    virsh_state = tmp_path / "virsh_state.json"
    ss_state = tmp_path / "ss_state.json"
    net_conf = tmp_path / "network.conf"
    ip_fwd = tmp_path / "ip_forward"
    sys_net = tmp_path / "sys_net"
    (sys_net / "eth0").mkdir(parents=True)
    (sys_net / "virbr0").mkdir(parents=True)
    (sys_net / "lo").mkdir(parents=True)

    net_conf.write_text('firewall_backend = "iptables"\n', encoding="utf-8")
    ip_fwd.write_text("1\n", encoding="utf-8")
    ss_state.write_text(json.dumps({
        "tcp": [
            "LISTEN 0 128 0.0.0.0:22 0.0.0.0:*",
            "LISTEN 0 128 192.168.122.1:53 0.0.0.0:*",
            "LISTEN 0 128 127.0.0.1:9179 0.0.0.0:*",
        ],
        "udp": [
            "UNCONN 0 0 192.168.122.1:53 0.0.0.0:*",
        ],
    }), encoding="utf-8")
    virsh_state.write_text(json.dumps({
        "version": "11.0.0",
        "networks": {
            "default": {"active": True, "xml": DEFAULT_NET_XML},
            "opennet": {"active": True, "xml": "<network><name>opennet</name><forward mode='open'/><bridge name='virbr1'/><ip address='10.1.0.1' netmask='255.255.255.0'/></network>"},
        },
        "vms": {
            "web01": {"state": "running", "xml": make_vm_xml("web01", "52:54:00:aa:bb:01")},
            "web02": {"state": "running", "xml": make_vm_xml("web02", "52:54:00:aa:bb:02")},
            "off01": {"state": "shut off", "xml": make_vm_xml("off01", "52:54:00:aa:bb:03")},
            "dyn01": {"state": "running", "xml": make_vm_xml("dyn01", "52:54:00:aa:bb:99")},
        },
        "leases": {
            "default": [
                "2026-11-29 10:00:00  52:54:00:aa:bb:01  ipv4  192.168.122.50/24  web01",
            ],
        },
    }), encoding="utf-8")

    # Save a kvm-vm definition showing dyn01 uses dynamic DHCP
    def_dir = tmp_path / "definitions"
    def_dir.mkdir()
    (def_dir / "dyn01.yaml").write_text(yaml.safe_dump({
        "version": 1,
        "vm": {"name": "dyn01"},
        "network": {"mode": "nat", "libvirt_network": "default", "ipv4": {"method": "dhcp"}},
    }), encoding="utf-8")

    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{sys_path}",
        "MOCK_IPT_STATE": str(ipt_state),
        "MOCK_VIRSH_STATE": str(virsh_state),
        "MOCK_SS_STATE": str(ss_state),
        "MOCK_NFT_HAS_LIBVIRT": "0",
        "KVM_VM_FORWARD_DIR": str(tmp_path / "forwards"),
        "KVM_VM_DEF_DIR": str(def_dir),
        "KVM_VM_STATE_DIR": str(tmp_path / "state"),
        "KVM_VM_FORWARD_HOOK_DIR": str(tmp_path / "hooks"),
        "KVM_VM_FORWARD_NETWORK_CONF": str(net_conf),
        "KVM_VM_FORWARD_PROC_IP_FORWARD": str(ip_fwd),
        "KVM_VM_FORWARD_SYS_NET": str(sys_net),
        "KVM_VM_FORWARD_SKIP_ROOT_CHECK": "1",
    }

    def run_cli(*cli_args: str, extra_env: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
        e = dict(env)
        if extra_env:
            e.update(extra_env)
        return subprocess.run(
            [sys.executable, str(TOOL), *cli_args],
            env=e,
            capture_output=True,
            text=True,
            timeout=15,
        )

    return {
        "tmp": tmp_path,
        "env": env,
        "run": run_cli,
        "ipt_state": ipt_state,
        "virsh_state": virsh_state,
        "net_conf": net_conf,
        "ip_fwd": ip_fwd,
        "hooks": tmp_path / "hooks",
        "forwards": tmp_path / "forwards",
    }


def test_preflight_failures(env_harness):
    run = env_harness["run"]

    # Clean host + VM passes
    ok = run("check", "web01", "--json")
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert json.loads(ok.stdout)["ok"] is True

    # ip_forward = 0 fails
    env_harness["ip_fwd"].write_text("0\n", encoding="utf-8")
    r = run("check", "web01")
    assert r.returncode == 1 and "ip_forward" in r.stdout
    env_harness["ip_fwd"].write_text("1\n", encoding="utf-8")

    # network.conf nftables fails
    env_harness["net_conf"].write_text('firewall_backend = "nftables"\n', encoding="utf-8")
    r = run("check", "web01")
    assert r.returncode == 1 and "nftables" in r.stdout
    env_harness["net_conf"].write_text('firewall_backend = "iptables"\n', encoding="utf-8")

    # Live nft table ip libvirt_network fails even if network.conf says iptables
    r = run("check", "web01", extra_env={"MOCK_NFT_HAS_LIBVIRT": "1"})
    assert r.returncode == 1 and "libvirt_network" in r.stdout

    # Dynamic DHCP VM without reservation fails
    r = run("check", "dyn01")
    assert r.returncode == 1 and "dynamic DHCP" in r.stdout

    # Non-NAT (open) network fails
    r = run("check", "--network", "opennet")
    assert r.returncode == 1 and "not 'nat'" in r.stdout

    # Inactive NAT network fails
    vs = json.loads(env_harness["virsh_state"].read_text())
    vs["networks"]["default"]["active"] = False
    env_harness["virsh_state"].write_text(json.dumps(vs))
    r = run("check", "web01")
    assert r.returncode == 1 and "not active" in r.stdout


def test_full_lifecycle_hooks_drift_and_rebuild(env_harness):
    run = env_harness["run"]
    q_hook = env_harness["hooks"] / "qemu.d/kvm-vm-forward"
    n_hook = env_harness["hooks"] / "network.d/kvm-vm-forward"

    # 1. Dry-run writes nothing
    dr = run("set", "web01", "--rule", "tcp:443", "--dry-run")
    assert dr.returncode == 0, dr.stdout + dr.stderr
    assert not (env_harness["forwards"] / "web01.yaml").exists()
    assert not q_hook.exists()

    # 2. Set rules on running VM (with range, allow, deny) -> applies immediately + first-hook notice
    res = run(
        "set", "web01",
        "--rule", "tcp:443,deny=198.51.100.0/24,comment=https",
        "--rule", "tcp:2222:22,allow=203.0.113.10;192.0.2.10-192.0.2.11,comment=ssh",
        "--rule", "udp:6000-6010",
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert "First-time libvirt hook installation detected" in res.stdout
    assert "no VM reboot required" in res.stdout
    assert (env_harness["forwards"] / "web01.yaml").is_file()
    assert q_hook.is_file() and n_hook.is_file()

    # Status must report clean SYNCED
    st = run("status", "--json")
    assert st.returncode == 0, st.stdout + st.stderr
    st_data = json.loads(st.stdout)
    assert st_data["ok"] is True
    assert st_data["vms"][0]["sync_state"] == "SYNCED"

    # 3. Overwrite web01 rules by running set again
    res2 = run("set", "web01", "--rule", "tcp:8443:443,listen_ip=203.0.113.5,interface=eth0")
    assert res2.returncode == 0, res2.stdout + res2.stderr
    assert "Updated forwarding rules" in res2.stdout
    assert "First-time" not in res2.stdout  # hooks already existed
    sh = run("show", "web01", "--json")
    assert sh.returncode == 0
    sh_data = json.loads(sh.stdout)
    assert len(sh_data["rules"]) == 1
    assert sh_data["rules"][0]["host_port"] == "8443"
    assert run("status").returncode == 0

    # 4. Cross-VM conflict check: web02 cannot claim port 8443 on 203.0.113.5
    bad_conflict = run("set", "web02", "--rule", "tcp:8440-8450")
    assert bad_conflict.returncode == 1
    assert "Port conflict" in bad_conflict.stdout

    # Host listening port 22 rejected by default, allowed with --force-host-port
    bad_ssh = run("set", "web02", "--rule", "tcp:22")
    assert bad_ssh.returncode == 1
    assert "lock you out of host SSH" in bad_ssh.stdout

    # Host dnsmasq on 192.168.122.1:53 must NOT falsely conflict with external port 53
    ok_dns = run("set", "web02", "--rule", "both:53")
    assert ok_dns.returncode == 0, ok_dns.stdout + ok_dns.stderr

    # 5. Shut-off VM saves config + hook without applying live chains or starting VM
    off = run("set", "off01", "--rule", "tcp:8080:80")
    assert off.returncode == 0, off.stdout + off.stderr
    assert "does not start VMs" in off.stdout
    st_off = json.loads(run("status", "off01", "--json").stdout)
    assert st_off["vms"][0]["sync_state"] == "INACTIVE"

    # 6. List with filters
    lst_all = json.loads(run("list", "--json").stdout)["forwards"]
    assert len(lst_all) == 4  # web01(1) + web02(tcp53,udp53) + off01(1)

    # 7. Simulate virsh net-start pushing LIBVIRT_FWI above KVM_VM_FWD_FLT -> status detects DRIFT
    ipt_data = json.loads(env_harness["ipt_state"].read_text())
    ipt_data["filter"]["FORWARD"] = ["-j LIBVIRT_FWI", "-j KVM_VM_FWD_FLT"]
    env_harness["ipt_state"].write_text(json.dumps(ipt_data))
    drift = run("status", "--json")
    assert drift.returncode == 1
    assert json.loads(drift.stdout)["forward_order"]["ok"] is False

    # Execute the REAL generated network.d hook -> fixes FORWARD ordering with empty stdout!
    nh_res = subprocess.run(
        [str(n_hook), "default", "started", "begin", "-"],
        env=env_harness["env"],
        capture_output=True,
        text=True,
    )
    assert nh_res.returncode == 0 and nh_res.stdout == ""
    assert run("status").returncode == 0

    # 8. Execute the REAL generated qemu.d hook (stopped -> start -> reconnect)
    stop_res = subprocess.run(
        [str(q_hook), "web01", "stopped", "end", "-"],
        env=env_harness["env"],
        capture_output=True,
        text=True,
    )
    assert stop_res.returncode == 0 and stop_res.stdout == ""
    # Since web01 is still marked running in virsh, status now detects DRIFT
    assert run("status", "web01").returncode == 1

    start_res = subprocess.run(
        [str(q_hook), "web01", "start", "begin", "-"],
        env=env_harness["env"],
        capture_output=True,
        text=True,
    )
    assert start_res.returncode == 0 and start_res.stdout == ""
    assert run("status", "web01").returncode == 0

    # Reconnect MUST exit 0 even if iptables fails (so libvirt never kills running VMs)
    rec_env = {**env_harness["env"], "MOCK_IPT_FAIL": "1"}
    rec_res = subprocess.run(
        [str(q_hook), "web01", "reconnect", "begin", "-"],
        env=rec_env,
        capture_output=True,
        text=True,
    )
    assert rec_res.returncode == 0 and rec_res.stdout == ""

    # 9. Disable web01 -> removes live rules, allows web02 to claim 8443; then re-enabling web01 detects conflict
    dis = run("disable", "web01")
    assert dis.returncode == 0
    assert json.loads(run("list", "--disabled", "--json").stdout)["forwards"][0]["vm"] == "web01"
    assert run("set", "web02", "--rule", "tcp:8443:443").returncode == 0
    reenable = run("enable", "web01")
    assert reenable.returncode == 1 and "Port conflict" in reenable.stdout

    # 10. Delete all configs -> cleans live chains and removes managed hooks
    assert run("delete", "web01").returncode == 1  # non-interactive without --yes rejected
    for vm in ("web01", "web02", "off01"):
        assert run("delete", vm, "--yes").returncode == 0
    assert not q_hook.exists() and not n_hook.exists()
    ipt_final = json.loads(env_harness["ipt_state"].read_text())
    assert "KVM_VM_FWD_NAT" not in ipt_final["nat"]
    assert "KVM_VM_FWD_FLT" not in ipt_final["filter"]


def test_file_input_live_ip_warning_orphan_and_hook_safety(env_harness):
    run = env_harness["run"]

    # 1. --file declarative YAML input with VM-level default_allow + per-rule override
    rules_file = env_harness["tmp"] / "web01-input.yaml"
    rules_file.write_text(yaml.safe_dump({
        "version": 1,
        "default_allow": ["203.0.113.10"],
        "rules": [
            {"protocol": "tcp", "host_port": 2222, "guest_port": 22},
            {"protocol": "tcp", "host_port": 443, "access": "all"},
        ],
    }), encoding="utf-8")

    # Simulate running VM holding a stale DHCP lease IP different from reservation -> warns without rebooting
    vs = json.loads(env_harness["virsh_state"].read_text())
    vs["leases"]["default"] = ["2026-11-29 10:00:00  52:54:00:aa:bb:01  ipv4  192.168.122.150/24  web01"]
    env_harness["virsh_state"].write_text(json.dumps(vs))

    res = run("set", "web01", "--file", str(rules_file))
    assert res.returncode == 0, res.stdout + res.stderr
    assert "does not reboot VMs" in res.stdout

    # 2. Legacy /etc/libvirt/hooks/qemu triggers warning without being overwritten
    legacy = env_harness["hooks"] / "qemu"
    legacy.write_text("#!/bin/sh\n# custom admin hook\nexit 0\n", encoding="utf-8")
    chk = run("check", "web01")
    assert "Existing monolithic hook" in chk.stdout
    assert "custom admin hook" in legacy.read_text(encoding="utf-8")

    # 3. Unmanaged hook at qemu.d/kvm-vm-forward is refused
    q_hook = env_harness["hooks"] / "qemu.d/kvm-vm-forward"
    q_hook.write_text("#!/bin/sh\n# hand written\n", encoding="utf-8")
    ref = run("rebuild")
    assert ref.returncode == 1 and "Refusing to overwrite unmanaged hook file" in ref.stdout
    q_hook.unlink()

    # 4. --no-apply updates hooks without touching live iptables
    ipt_before = env_harness["ipt_state"].read_text()
    no_app = run("set", "web01", "--rule", "tcp:8080:80", "--no-apply")
    assert no_app.returncode == 0
    assert env_harness["ipt_state"].read_text() == ipt_before
    assert "Skipped live iptables changes" in no_app.stdout

    # 5. Rebuild syncs drifted live iptables and prunes orphan chains
    ipt_data = json.loads(env_harness["ipt_state"].read_text())
    ipt_data["nat"]["KVMF_N_deadbeef"] = []
    env_harness["ipt_state"].write_text(json.dumps(ipt_data))
    reb = run("rebuild")
    assert reb.returncode == 0, reb.stdout + reb.stderr
    assert "Pruned orphan iptables chains" in reb.stdout
    assert "KVMF_N_deadbeef" not in json.loads(env_harness["ipt_state"].read_text())["nat"]

    # 6. Deleting VM from libvirt turns config into ORPHAN_VM; rebuild fails fast
    vs = json.loads(env_harness["virsh_state"].read_text())
    del vs["vms"]["web01"]
    env_harness["virsh_state"].write_text(json.dumps(vs))
    st = run("status", "--json")
    assert st.returncode == 1
    assert json.loads(st.stdout)["vms"][0]["sync_state"] == "ORPHAN_VM"
    assert run("rebuild").returncode == 1


def test_static_ip_matrix_shifted_range_and_edge_cases(env_harness):
    run = env_harness["run"]
    def_dir = Path(env_harness["env"]["KVM_VM_DEF_DIR"])

    # Add unmanaged VMs and kvm-vm static-IP VMs to virsh fixture
    vs = json.loads(env_harness["virsh_state"].read_text())
    vs["vms"]["static_ok"] = {"state": "running", "xml": make_vm_xml("static_ok", "52:54:00:aa:bb:10")}
    vs["vms"]["static_in_pool"] = {"state": "running", "xml": make_vm_xml("static_in_pool", "52:54:00:aa:bb:11")}
    vs["vms"]["unmanaged"] = {"state": "running", "xml": make_vm_xml("unmanaged", "52:54:00:aa:bb:12")}
    env_harness["virsh_state"].write_text(json.dumps(vs))

    (def_dir / "static_ok.yaml").write_text(yaml.safe_dump({
        "version": 1,
        "vm": {"name": "static_ok"},
        "network": {"mode": "nat", "libvirt_network": "default", "ipv4": {"method": "static", "address": "192.168.122.60/24"}},
    }), encoding="utf-8")
    (def_dir / "static_in_pool.yaml").write_text(yaml.safe_dump({
        "version": 1,
        "vm": {"name": "static_in_pool"},
        "network": {"mode": "nat", "libvirt_network": "default", "ipv4": {"method": "static", "address": "192.168.122.150/24"}},
    }), encoding="utf-8")

    # kvm-vm static IP outside DHCP pool succeeds + shifted 1:1 range uses baseport
    r_ok = run("set", "static_ok", "--rule", "tcp:8000-8010:9000-9010")
    assert r_ok.returncode == 0, r_ok.stdout + r_ok.stderr
    sh_data = json.loads(run("show", "static_ok", "--json").stdout)
    assert any("192.168.122.60:9000-9010/8000" in line for line in sh_data["iptables"]["nat"])
    assert any("--dport 9000:9010" in line for line in sh_data["iptables"]["filter"])
    assert run("status", "static_ok").returncode == 0

    # kvm-vm static IP inside DHCP pool without reservation fails
    r_pool = run("check", "static_in_pool")
    assert r_pool.returncode == 1 and "inside the dynamic DHCP range" in r_pool.stdout

    # Unmanaged VM without --guest-ip fails; inside DHCP pool fails; outside pool succeeds
    assert run("check", "unmanaged").returncode == 1
    assert run("check", "unmanaged", "--guest-ip", "192.168.122.150").returncode == 1
    assert run("check", "unmanaged", "--guest-ip", "192.168.122.61").returncode == 0

    # --force-host-port allows overriding port 22 with a warning
    r_force = run("set", "unmanaged", "--guest-ip", "192.168.122.61", "--rule", "tcp:22", "--force-host-port")
    assert r_force.returncode == 0, r_force.stdout + r_force.stderr
    assert "[WARN] host_ports" in r_force.stdout

    # Old libvirt (< 6.5.0) fails preflight
    vs["version"] = "6.0.0"
    env_harness["virsh_state"].write_text(json.dumps(vs))
    r_old = run("check", "web01")
    assert r_old.returncode == 1 and "older than 6.5.0" in r_old.stdout
    vs["version"] = "11.0.0"
    env_harness["virsh_state"].write_text(json.dumps(vs))

    # Active NAT network with missing LIBVIRT_FWI chain fails preflight
    ipt_data = json.loads(env_harness["ipt_state"].read_text())
    del ipt_data["filter"]["LIBVIRT_FWI"]
    env_harness["ipt_state"].write_text(json.dumps(ipt_data))
    r_fwi = run("check", "web01")
    assert r_fwi.returncode == 1 and "LIBVIRT_FWI" in r_fwi.stdout

