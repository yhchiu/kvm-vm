from pathlib import Path
import runpy

import pytest

from test_unit import kvm_vm as vm

ROOT = Path(__file__).resolve().parents[1]
config = runpy.run_path(str(ROOT / "tools/kvm_vm_config.py"))
parse = config["parse_config"]


def test_literal_host_settings():
    entries = parse(["# local settings", 'KVM_VM_DISK_DIR="/disk one/$HOME" # path',
                     "KVM_VM_VCPUS=4"], "config.env")
    assert entries == {"KVM_VM_DISK_DIR": "/disk one/$HOME", "KVM_VM_VCPUS": "4"}


@pytest.mark.parametrize("line", ["KVM_VM_CORE=/tmp/tool", "PATH=/bin", "KVM_VM_DISK_DIR=relative",
                                  "KVM_VM_OS='missing quote", "KVM_VM_DNS=", "KVM_VM_OS"])
def test_invalid_setting_has_location(line):
    with pytest.raises(ValueError, match=r"config.env:2:"):
        parse(["", line], "config.env")


@pytest.fixture
def defaults(monkeypatch):
    values = {"KVM_VM_NAME": "guest", "KVM_VM_VCPUS": "4", "KVM_VM_OS": "debian13",
              "KVM_VM_IPV4": "192.0.2.10/24", "KVM_VM_GATEWAY": "192.0.2.1",
              "KVM_VM_DNS": "192.0.2.53", "KVM_VM_MACVTAP": "eno1",
              "KVM_VM_MEMORY_MIB": "4096", "KVM_VM_DISK_GIB": "35"}
    monkeypatch.setattr(vm, "HOST_CONFIG", values)
    return {"cloud_init": {"ssh_authorized_keys": ["ssh-ed25519 AAAA test"]}}


def test_definition_uses_host_defaults(defaults):
    cfg = vm.normalize_definition(defaults)
    assert cfg["vm"]["name"] == "guest" and cfg["vm"]["vcpus"] == 4
    assert cfg["vm"]["memory_mib"] == 4096 and cfg["storage"]["disk_gib"] == 35
    assert cfg["storage"]["image"]["distro"] == "debian13"
    assert cfg["network"]["parent"] == "eno1"
    assert cfg["network"]["ipv4"] == {"method": "static", "address": "192.0.2.10/24",
                                     "gateway": "192.0.2.1", "dns": ["192.0.2.53"]}


def test_v2_only_host_defaults_to_almalinux10_for_new_vms(defaults, monkeypatch, tmp_path):
    del vm.HOST_CONFIG["KVM_VM_OS"]
    monkeypatch.setattr(vm, "local_cpu_flags", lambda: vm.X86_V2 | {"avx"})
    cfg = vm.normalize_definition(defaults)
    assert cfg["storage"]["image"]["distro"] == cfg["vm"]["os_variant"] == "almalinux10-v2"
    assert vm.project_provisioning(cfg, tmp_path)["image"]["distro"] == "almalinux10-v2"
    assert vm.normalize_definition(defaults, for_clone=True)["storage"]["image"]["distro"] is None
    with pytest.raises(vm.KVMError, match="For create"):
        vm.normalize_definition({"vm": {"name": "saved"}, **defaults}, use_host_defaults=False)


@pytest.mark.parametrize("flags", [None, {"cx16"}, vm.X86_V3, vm.X86_V3 | {"avx512f"}])
def test_no_implicit_image_on_other_hosts(defaults, flags, monkeypatch):
    del vm.HOST_CONFIG["KVM_VM_OS"]
    monkeypatch.setattr(vm, "local_cpu_flags", lambda: flags)
    with pytest.raises(vm.KVMError, match="For create"):
        vm.normalize_definition(defaults)


def test_explicit_image_wins_over_v2_default(defaults, monkeypatch):
    monkeypatch.setattr(vm, "local_cpu_flags", lambda: pytest.fail("unexpected CPU probe"))
    assert vm.normalize_definition(defaults)["storage"]["image"]["distro"] == "debian13"
    vm.HOST_CONFIG.update(parse(["KVM_VM_OS=almalinux10-v2"], "config.env"))
    assert vm.normalize_definition(defaults)["storage"]["image"]["distro"] == "almalinux10-v2"
    del vm.HOST_CONFIG["KVM_VM_OS"]
    for key, value in (("distro", "almalinux10"), ("url", "https://os.example/cloud.qcow2"),
                       ("path", "/images/base.qcow2")):
        defaults["storage"] = {"image": {key: value}}
        assert vm.normalize_definition(defaults)["storage"]["image"][key] == value
    monkeypatch.setenv("KVM_VM_OS", "rocky9")
    assert vm.normalize_definition(defaults)["storage"]["image"]["distro"] == "rocky9"


def test_yaml_and_environment_precedence(defaults, monkeypatch):
    defaults.update(vm={"name": "app", "vcpus": 2}, storage={"image": {"path": "/images/app.img"}},
                    network={"mode": "nat", "ipv4": {"method": "static", "dns": []}})
    cfg = vm.normalize_definition(defaults)
    assert cfg["vm"]["vcpus"] == 2
    assert cfg["storage"]["image"]["path"] == "/images/app.img"
    assert cfg["storage"]["image"]["distro"] is None
    assert cfg["network"]["mode"] == "nat" and cfg["network"]["ipv4"]["dns"] == []
    monkeypatch.setenv("KVM_VM_VCPUS", "8")
    monkeypatch.setenv("KVM_VM_DNS", "192.0.2.54")
    assert vm.normalize_definition(defaults)["vm"]["vcpus"] == 8
    assert vm.normalize_definition(defaults)["network"]["ipv4"]["dns"] == ["192.0.2.54"]


def test_clone_prefers_source_and_reinstall_ignores_file(defaults):
    cfg = vm.normalize_definition(defaults, for_clone=True)
    vm.inherit_os_variant(cfg, "source", {"vm": {"os_variant": "rocky9"}})
    assert cfg["vm"]["os_variant"] == "rocky9"
    defaults.update(vm={"name": "saved"}, storage={"image": {"distro": "rocky9"}})
    saved = vm.normalize_definition(defaults, use_host_defaults=False)
    assert saved["vm"]["vcpus"] == 2
    assert saved["network"]["ipv4"] == {"method": "dhcp"}


def test_reader_rejects_unsafe_file(tmp_path):
    path = tmp_path / "config.env"
    assert config["read_config"](path) == {}
    path.write_text("KVM_VM_VCPUS=4\n", encoding="utf-8")
    path.chmod(0o666)
    with pytest.raises(ValueError, match="ownership"):
        config["read_config"](path)
    path.unlink()
    path.symlink_to(tmp_path / "missing")
    with pytest.raises(ValueError, match="ownership"):
        config["read_config"](path)


@pytest.mark.parametrize(("tool", "variable", "accessor"), [
    ("kvm-vm-forward", "KVM_VM_STATE_DIR", "state_dir"),
    ("kvm-vm-nat-ip", "KVM_VM_DEF_DIR", "def_dir"),
])
def test_companion_uses_host_settings(tmp_path, monkeypatch, tool, variable, accessor):
    from collections import ChainMap
    import os

    load_tool = runpy.run_path
    settings = ChainMap(os.environ, {variable: str(tmp_path)})
    monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(runpy, "run_path", lambda reader: {"HOST_SETTINGS": settings})
    module = load_tool(str(ROOT / "tools" / tool))
    assert module[accessor]() == tmp_path
    monkeypatch.setenv(variable, str(tmp_path / "override"))
    assert module[accessor]() == tmp_path / "override"
