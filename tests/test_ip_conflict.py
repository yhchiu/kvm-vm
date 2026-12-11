"""Offline tests for local-host static IP conflict checks and --allow-ip-conflict."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "kvm-vm"


def load_kvm_vm():
    if "kvm_vm" in sys.modules:
        return sys.modules["kvm_vm"]
    loader = importlib.machinery.SourceFileLoader("kvm_vm", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    loader.exec_module(mod)
    return mod


kvm_vm = load_kvm_vm()


def minimal_static_raw(
    *,
    name: str = "web02",
    mode: str = "bridge",
    bridge: str = "br0",
    parent: str = "eno1",
    libvirt_network: str = "default",
    address: str = "192.0.2.50/24",
    gateway: str = "192.0.2.1",
    start: bool = True,
) -> dict:
    net: dict = {
        "mode": mode,
        "ipv4": {"method": "static", "address": address, "gateway": gateway, "dns": ["192.0.2.53"]},
    }
    if mode == "bridge":
        net["bridge"] = bridge
    elif mode == "macvtap":
        net["parent"] = parent
    else:
        net["libvirt_network"] = libvirt_network
    return {
        "version": 1,
        "vm": {"name": name, "start": start},
        "storage": {"image": {"distro": "debian13"}},
        "network": net,
        "cloud_init": {"ssh_authorized_keys": ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIK111111111111111111111111111111111111111 test@example"]},
    }


# ---------------------------------------------------------------------------
# Offline static IPv4 sanity checks (validate / normalize_definition)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("address, gateway, match", [
    ("192.0.2.1/24", "192.0.2.1", "cannot equal its gateway"),
    ("192.0.2.0/24", "192.0.2.1", "network or broadcast"),
    ("192.0.2.255/24", "192.0.2.1", "network or broadcast"),
    ("127.0.0.10/8", "127.0.0.1", "Invalid static IPv4"),
    ("0.0.0.0/24", "192.0.2.1", "Invalid static IPv4"),
    ("224.0.0.1/24", "192.0.2.1", "Invalid static IPv4"),
    ("2001:db8::10/64", "192.0.2.1", "must be IPv4"),
    ("192.0.2.10/24", "2001:db8::1", "must be IPv4"),
])
def test_offline_static_ipv4_sanity_rejects_invalid_addresses(address, gateway, match):
    raw = minimal_static_raw(address=address, gateway=gateway)
    with pytest.raises(kvm_vm.KVMError, match=match):
        kvm_vm.normalize_definition(raw)


def test_offline_static_ipv4_allows_point_to_point_slash_31_and_32():
    for addr, gw in (("192.0.2.10/32", "192.0.2.1"), ("192.0.2.0/31", "192.0.2.1")):
        cfg = kvm_vm.normalize_definition(minimal_static_raw(address=addr, gateway=gw))
        assert cfg["network"]["ipv4"]["address"] == addr


# ---------------------------------------------------------------------------
# Local-host static IP conflict detection
# ---------------------------------------------------------------------------

def _patch_host_env(
    monkeypatch,
    tmp_path: Path,
    *,
    host_ifaces: list | None = None,
    all_domains: list[str] | None = None,
    running_domains: list[str] | None = None,
    domain_xmls: dict[str, str] | None = None,
    domifaddrs: dict[str, str] | None = None,
    net_xmls: dict[str, str] | None = None,
    timeout_domains: set[str] | None = None,
):
    def_dir = tmp_path / "definitions"
    def_dir.mkdir(exist_ok=True)
    monkeypatch.setattr(kvm_vm, "DEF_DIR", def_dir)
    monkeypatch.setattr(kvm_vm, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(kvm_vm, "VM_DIR", tmp_path / "vm")
    monkeypatch.setattr(kvm_vm, "CLOUD_DIR", tmp_path / "cloud")
    monkeypatch.setattr(kvm_vm, "BASE_DIR", tmp_path / "base")
    monkeypatch.setattr(kvm_vm.shutil, "which", lambda cmd: f"/usr/bin/{cmd}")

    def fake_run(cmd, *, check=True, capture=False, input_text=None, timeout=None):
        if cmd[:2] == ["ip", "-j"]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps(host_ifaces or []), "")
        if cmd[0] == "virsh":
            sub = cmd[3]
            if sub == "list" and "--all" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "\n".join(all_domains or []) + "\n", "")
            if sub == "list" and "--state-running" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "\n".join(running_domains or []) + "\n", "")
            if sub == "dumpxml":
                xml = (domain_xmls or {}).get(cmd[4], "")
                return subprocess.CompletedProcess(cmd, 0 if xml else 1, xml, "")
            if sub == "domiflist":
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if sub == "domifaddr":
                vm = cmd[4]
                if vm in (timeout_domains or set()):
                    raise subprocess.TimeoutExpired(cmd, timeout or 3.0)
                out = (domifaddrs or {}).get(vm, "")
                return subprocess.CompletedProcess(cmd, 0 if out else 1, out, "")
            if sub == "net-dumpxml":
                xml = (net_xmls or {}).get(cmd[4], "")
                return subprocess.CompletedProcess(cmd, 0 if xml else 1, xml, "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(kvm_vm, "run", fake_run)
    return def_dir


def test_detects_conflict_with_shut_off_managed_vm_definition_bridge_and_macvtap(tmp_path, monkeypatch):
    def_dir = _patch_host_env(monkeypatch, tmp_path, all_domains=["web01", "mac01"])
    kvm_vm.yaml_dump(def_dir / "web01.yaml", kvm_vm.normalize_definition(
        minimal_static_raw(name="web01", mode="bridge", bridge="br0", address="192.0.2.50/24")
    ))
    kvm_vm.yaml_dump(def_dir / "mac01.yaml", kvm_vm.normalize_definition(
        minimal_static_raw(name="mac01", mode="macvtap", parent="eno1", address="198.51.100.20/24", gateway="198.51.100.1")
    ))

    # Same bridge + same IP -> fails even though web01 is shut off!
    cfg_br = kvm_vm.normalize_definition(minimal_static_raw(name="web02", mode="bridge", bridge="br0", address="192.0.2.50/24"))
    with pytest.raises(kvm_vm.KVMError, match=r"(?s)existing VM 'web01'.*--no-start --allow-ip-conflict"):
        kvm_vm.check_local_ip_conflicts(cfg_br)

    # Same Macvtap parent + same IP -> fails without needing QGA!
    cfg_mac = kvm_vm.normalize_definition(
        minimal_static_raw(name="mac02", mode="macvtap", parent="eno1", address="198.51.100.20/24", gateway="198.51.100.1")
    )
    with pytest.raises(kvm_vm.KVMError, match="existing VM 'mac01'"):
        kvm_vm.check_local_ip_conflicts(cfg_mac)

    # Different isolated bridge / parent -> NO false positive
    cfg_other_br = kvm_vm.normalize_definition(minimal_static_raw(name="web02", mode="bridge", bridge="br1", address="192.0.2.50/24"))
    assert kvm_vm.check_local_ip_conflicts(cfg_other_br) == []
    cfg_other_mac = kvm_vm.normalize_definition(
        minimal_static_raw(name="mac02", mode="macvtap", parent="eno2", address="198.51.100.20/24", gateway="198.51.100.1")
    )
    assert kvm_vm.check_local_ip_conflicts(cfg_other_mac) == []


def test_ignores_stale_definition_of_deleted_domain_and_reinstall_self(tmp_path, monkeypatch):
    # stale01.yaml exists in DEF_DIR, but libvirt no longer has domain stale01
    def_dir = _patch_host_env(monkeypatch, tmp_path, all_domains=["web01"])
    kvm_vm.yaml_dump(def_dir / "stale01.yaml", kvm_vm.normalize_definition(
        minimal_static_raw(name="stale01", address="192.0.2.50/24")
    ))
    kvm_vm.yaml_dump(def_dir / "web01.yaml", kvm_vm.normalize_definition(
        minimal_static_raw(name="web01", address="192.0.2.51/24")
    ))

    # Reusing stale01's IP succeeds
    cfg = kvm_vm.normalize_definition(minimal_static_raw(name="web02", address="192.0.2.50/24"))
    assert kvm_vm.check_local_ip_conflicts(cfg) == []

    # Reinstalling web01 skips itself
    cfg_self = kvm_vm.normalize_definition(minimal_static_raw(name="web01", address="192.0.2.51/24"))
    assert kvm_vm.check_local_ip_conflicts(cfg_self, skip_vm="web01") == []


def test_detects_host_interface_nat_dhcp_reservation_and_unmanaged_running_vm(tmp_path, monkeypatch):
    _patch_host_env(
        monkeypatch,
        tmp_path,
        host_ifaces=[
            {"ifname": "lo", "addr_info": [{"local": "127.0.0.1"}]},
            {"ifname": "br0", "addr_info": [{"local": "192.0.2.10"}]},
        ],
        all_domains=["unmanaged01", "hungqga01"],
        running_domains=["unmanaged01", "hungqga01"],
        domain_xmls={
            "unmanaged01": "<domain><devices><interface type='bridge'><source bridge='br0'/></interface></devices></domain>",
            "hungqga01": "<domain><devices><interface type='bridge'><source bridge='br0'/></interface></devices></domain>",
        },
        domifaddrs={
            "unmanaged01": " eth0  52:54:00:aa:bb:11  ipv4  192.0.2.77/24\n",
        },
        net_xmls={
            "default": "<network><ip address='192.168.122.1' netmask='255.255.255.0'><dhcp><host mac='52:54:00:aa:bb:22' name='nat01' ip='192.168.122.50'/></dhcp></ip></network>",
        },
        timeout_domains={"hungqga01"},
    )

    # Host interface IP conflict
    cfg_host = kvm_vm.normalize_definition(minimal_static_raw(name="web02", address="192.0.2.10/24"))
    with pytest.raises(kvm_vm.KVMError, match="KVM host interface 'br0'"):
        kvm_vm.check_local_ip_conflicts(cfg_host)

    # Unmanaged running VM conflict (while hungqga01 times out gracefully without crashing)
    cfg_unmanaged = kvm_vm.normalize_definition(minimal_static_raw(name="web02", address="192.0.2.77/24"))
    with pytest.raises(kvm_vm.KVMError, match="running VM 'unmanaged01'"):
        kvm_vm.check_local_ip_conflicts(cfg_unmanaged)

    # NAT DHCP reservation conflict
    cfg_nat = kvm_vm.normalize_definition(
        minimal_static_raw(name="nat02", mode="nat", libvirt_network="default", address="192.168.122.50/24", gateway="192.168.122.1")
    )
    with pytest.raises(kvm_vm.KVMError, match="libvirt DHCP reservation for 'nat01'"):
        kvm_vm.check_local_ip_conflicts(cfg_nat)


def test_allow_ip_conflict_requires_no_start_and_warns_when_allowed(tmp_path, monkeypatch, caplog):
    def_dir = _patch_host_env(monkeypatch, tmp_path, all_domains=["web01"])
    kvm_vm.yaml_dump(def_dir / "web01.yaml", kvm_vm.normalize_definition(
        minimal_static_raw(name="web01", address="192.0.2.50/24")
    ))

    cfg_auto_start = kvm_vm.normalize_definition(minimal_static_raw(name="web01-new", address="192.0.2.50/24", start=True))

    # --allow-ip-conflict without --no-start (and vm.start: true) MUST be refused
    with pytest.raises(kvm_vm.KVMError, match="--allow-ip-conflict requires --no-start"):
        kvm_vm.check_local_ip_conflicts(cfg_auto_start, no_start=False, allow_conflict=True)

    # --allow-ip-conflict WITH --no-start succeeds and logs a clear warning
    with caplog.at_level("WARNING"):
        conflicts = kvm_vm.check_local_ip_conflicts(cfg_auto_start, no_start=True, allow_conflict=True)
    assert len(conflicts) == 1
    assert any("Allowing IP conflict" in rec.message and "web01" in rec.message for rec in caplog.records)

    # Also allowed when vm.start: false in YAML
    cfg_no_start_yaml = kvm_vm.normalize_definition(minimal_static_raw(name="web01-new", address="192.0.2.50/24", start=False))
    conflicts2 = kvm_vm.check_local_ip_conflicts(cfg_no_start_yaml, no_start=False, allow_conflict=True)
    assert len(conflicts2) == 1


def test_create_and_clone_dry_run_enforce_ip_conflict_and_escape_hatch(tmp_path, monkeypatch):
    def_dir = _patch_host_env(monkeypatch, tmp_path, all_domains=["web01"])
    kvm_vm.yaml_dump(def_dir / "web01.yaml", kvm_vm.normalize_definition(
        minimal_static_raw(name="web01", address="192.0.2.50/24")
    ))

    # Prepare create & clone mocks
    src_disk = tmp_path / "vm" / "web01.qcow2"
    src_disk.parent.mkdir(parents=True, exist_ok=True)
    src_disk.write_bytes(b"disk")
    for fn in ("require_commands", "require_cloud_seed_generator", "ensure_dirs",
               "validate_network_attachment", "check_base_disk_capacity",
               "check_recovery_metadata", "verify_sysprep_compatibility",
               "check_clone_disk_capacity"):
        monkeypatch.setattr(kvm_vm, fn, lambda *a, **kw: None)
    monkeypatch.setattr(kvm_vm, "domain_exists", lambda name: name == "web01")
    monkeypatch.setattr(kvm_vm, "domain_state", lambda name: "shut off")
    monkeypatch.setattr(kvm_vm, "load_state", lambda name: {"disk": str(src_disk)} if name == "web01" else None)
    monkeypatch.setattr(kvm_vm, "checked_domain_disk", lambda name, st, **kw: src_disk)
    monkeypatch.setattr(kvm_vm, "existing_macs", lambda: set())

    dup_yaml = tmp_path / "web02.yaml"
    kvm_vm.yaml_dump(dup_yaml, minimal_static_raw(name="web02", address="192.0.2.50/24"))

    # create --dry-run rejects duplicate IP
    args_create = kvm_vm.build_parser().parse_args(["create", str(dup_yaml), "--dry-run"])
    with pytest.raises(kvm_vm.KVMError, match="Static IP conflict detected"):
        kvm_vm.cmd_create(args_create)

    # create --dry-run --no-start --allow-ip-conflict succeeds
    args_create_ok = kvm_vm.build_parser().parse_args(
        ["create", str(dup_yaml), "--dry-run", "--no-start", "--allow-ip-conflict"]
    )
    assert kvm_vm.cmd_create(args_create_ok) == 0

    # clone --dry-run rejects cloning with same IP as shut-off source VM web01
    clone_yaml = tmp_path / "web02-clone.yaml"
    clone_raw = minimal_static_raw(name="web02", address="192.0.2.50/24")
    clone_raw["storage"].pop("image", None)
    kvm_vm.yaml_dump(clone_yaml, clone_raw)

    args_clone = kvm_vm.build_parser().parse_args(["clone", "web01", str(clone_yaml), "--dry-run"])
    with pytest.raises(kvm_vm.KVMError, match="existing VM 'web01'"):
        kvm_vm.cmd_clone(args_clone)

    # clone --dry-run --no-start --allow-ip-conflict succeeds
    args_clone_ok = kvm_vm.build_parser().parse_args(
        ["clone", "web01", str(clone_yaml), "--dry-run", "--no-start", "--allow-ip-conflict"]
    )
    assert kvm_vm.cmd_clone(args_clone_ok) == 0
