"""Unit tests for kvm-vm pure-Python functions.

Run with: python3 -m pytest tests/test_unit.py -v
"""

from __future__ import annotations

import importlib.util
import io
import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from importlib.machinery import SourceFileLoader

from legacy_seed import seed_legacy_state

# Import kvm-vm as a module despite the extensionless and hyphenated filename.
_SCRIPT = Path(__file__).resolve().parent.parent / "kvm-vm"
_loader = SourceFileLoader("kvm_vm", str(_SCRIPT))
_spec = importlib.util.spec_from_loader("kvm_vm", _loader)
kvm_vm = importlib.util.module_from_spec(_spec)
sys.modules["kvm_vm"] = kvm_vm
_spec.loader.exec_module(kvm_vm)


@pytest.fixture(autouse=True)
def isolated_state_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(kvm_vm, "STATE_DIR", tmp_path / "state")


def lifecycle_probe(cmd, disk, **kwargs):
    """Read-only host responses for older orchestration tests."""
    stdout = ""
    if cmd[0] == "virt-customize":
        return subprocess.CompletedProcess(cmd, 0, "", "")
    if cmd[0] == "qemu-img":
        stdout = json.dumps({"format": "qcow2", "virtual-size": 20 * 1024**3})
    elif cmd[3] == "dumpxml":
        root = kvm_vm.ET.Element("domain")
        devices = kvm_vm.ET.SubElement(root, "devices")
        item = kvm_vm.ET.SubElement(devices, "disk", type="file", device="disk")
        kvm_vm.ET.SubElement(item, "source", file=str(disk))
        kvm_vm.ET.SubElement(item, "target", dev="vda")
        stdout = kvm_vm.ET.tostring(root, encoding="unicode")
    elif cmd[3] == "domjobinfo":
        stdout = "Job type: None"
    elif cmd[3] not in ("checkpoint-list", "snapshot-list", "blockjob", "list", "destroy"):
        raise AssertionError(cmd)
    return subprocess.CompletedProcess(cmd, 0, stdout, "")


# --- dig() ---

class TestDig:
    def test_nested_key(self):
        assert kvm_vm.dig({"a": {"b": 1}}, "a", "b") == 1

    def test_missing_key_returns_default(self):
        assert kvm_vm.dig({"a": 1}, "x", default="nope") == "nope"

    def test_non_dict_intermediate_returns_default(self):
        assert kvm_vm.dig({"a": 42}, "a", "b", default=None) is None


# --- generate_mac() ---

class TestGenerateMac:
    def test_format(self):
        mac = kvm_vm.generate_mac()
        assert mac.startswith("52:54:00:")
        assert kvm_vm.MAC_RE.match(mac)

    def test_exclude(self):
        fixed = "52:54:00:aa:bb:cc"
        alt = "52:54:00:11:22:33"
        # Return fixed first, then alt
        with patch("kvm_vm.random.randrange", side_effect=[0xAA, 0xBB, 0xCC, 0x11, 0x22, 0x33]):
            result = kvm_vm.generate_mac(exclude={fixed})
        assert result == alt

    def test_exhaustion_raises(self):
        with patch("kvm_vm.random.randrange", return_value=0xAA):
            with pytest.raises(kvm_vm.KVMError, match="Could not generate a unique MAC"):
                kvm_vm.generate_mac(exclude={"52:54:00:aa:aa:aa"})


# --- normalize_definition() ---

def _minimal_raw(**overrides):
    """Build a minimal valid raw definition dict."""
    base = {
        "version": 1,
        "vm": {"name": "test01"},
        "storage": {"image": {"distro": "ubuntu24.04"}},
        "network": {"ipv4": {"method": "dhcp"}},
        "cloud_init": {"ssh_authorized_keys": ["ssh-ed25519 AAAA... test@test"]},
    }
    base.update(overrides)
    return base


class TestNormalizeDefinition:
    def test_defaults(self):
        cfg = kvm_vm.normalize_definition(_minimal_raw())
        assert cfg["vm"]["vcpus"] == 2
        assert cfg["vm"]["memory_mib"] == 2048
        assert cfg["storage"]["disk_gib"] == 20
        assert cfg["network"]["mode"] == "bridge"
        assert cfg["network"]["bridge"] == "br0"
        assert cfg["network"]["mac"] == "auto"
        assert cfg["cloud_init"]["ssh_port"] == 22

    def test_disk_bus_cannot_inject_virt_install_options(self):
        raw = _minimal_raw()
        raw["storage"] = {"image": {"distro": "ubuntu24.04"}, "bus": "virtio,path=/tmp/evil.qcow2"}
        with pytest.raises(kvm_vm.KVMError, match="storage.bus"):
            kvm_vm.normalize_definition(raw)

    def test_nic_model_cannot_inject_virt_install_options(self):
        raw = _minimal_raw()
        raw["network"] = {"ipv4": {"method": "dhcp"}, "model": "virtio,bridge=br-injected"}
        with pytest.raises(kvm_vm.KVMError, match="network.model"):
            kvm_vm.normalize_definition(raw)

    def test_bridge_name_cannot_inject_virt_install_options(self):
        raw = _minimal_raw()
        raw["network"] = {"ipv4": {"method": "dhcp"}, "bridge": "br0,mac=52:54:00:00:00:01"}
        with pytest.raises(kvm_vm.KVMError, match="network.bridge"):
            kvm_vm.normalize_definition(raw)

    def test_libvirt_network_name_cannot_inject_virt_install_options(self):
        raw = _minimal_raw()
        raw["network"] = {"mode": "nat", "ipv4": {"method": "dhcp"}, "libvirt_network": "default,model=e1000"}
        with pytest.raises(kvm_vm.KVMError, match="libvirt_network"):
            kvm_vm.normalize_definition(raw)

    @pytest.mark.parametrize("for_clone", [False, True])
    @pytest.mark.parametrize("requested, expected", [(None, "q35"), ("q35", "q35"),
                                                       ("pc", "pc"), ("pc-q35-9.2", "pc-q35-9.2")])
    def test_machine(self, for_clone, requested, expected):
        raw = _minimal_raw()
        if requested is not None:
            raw["vm"]["machine"] = requested
        cfg = kvm_vm.normalize_definition(raw, for_clone=for_clone)
        assert cfg["vm"]["machine"] == expected
        assert kvm_vm.normalize_definition(cfg, for_clone=for_clone)["vm"]["machine"] == expected

    @pytest.mark.parametrize("machine", [None, "", " ", 123, True, [], {}, "q35,foo=bar", "--help", "q35 pc"])
    def test_invalid_machine(self, machine):
        raw = _minimal_raw()
        raw["vm"]["machine"] = machine
        with pytest.raises(kvm_vm.KVMError, match="vm.machine"):
            kvm_vm.normalize_definition(raw)

    @pytest.mark.parametrize("port", [1, 22, 2222, 65535])
    def test_ssh_port(self, port):
        raw = _minimal_raw()
        raw["cloud_init"]["ssh_port"] = port
        cfg = kvm_vm.normalize_definition(raw)
        assert cfg["cloud_init"]["ssh_port"] == port
        assert kvm_vm.normalize_definition(cfg)["cloud_init"]["ssh_port"] == port
        assert kvm_vm.normalize_definition(raw, for_clone=True)["cloud_init"]["ssh_port"] == port

    @pytest.mark.parametrize("port", [0, -1, 65536, True, False, None, "2222", "bad", 22.5, [], {}])
    def test_invalid_ssh_port(self, port):
        raw = _minimal_raw()
        raw["cloud_init"]["ssh_port"] = port
        with pytest.raises(kvm_vm.KVMError, match="cloud_init.ssh_port must be an integer between 1 and 65535"):
            kvm_vm.normalize_definition(raw)

    def test_default_bridge_env_var(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_BRIDGE", "custombr0")
        cfg = kvm_vm.normalize_definition(_minimal_raw())
        assert cfg["network"]["bridge"] == "custombr0"

    def test_env_override_bridge_overrides_yaml(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_BRIDGE", "overridebr0")
        raw = _minimal_raw(network={"mode": "bridge", "bridge": "origbr99", "ipv4": {"method": "dhcp"}})
        cfg = kvm_vm.normalize_definition(raw)
        assert cfg["network"]["bridge"] == "overridebr0"

    def test_env_override_bridge_switches_nat_mode(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_BRIDGE", "overridebr0")
        raw = _minimal_raw(network={"mode": "nat", "libvirt_network": "default", "ipv4": {"method": "dhcp"}})
        cfg = kvm_vm.normalize_definition(raw)
        assert cfg["network"]["mode"] == "bridge"
        assert cfg["network"]["bridge"] == "overridebr0"
        assert "libvirt_network" not in cfg["network"]

    def test_env_override_bridge_empty_raises(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_BRIDGE", "  ")
        with pytest.raises(kvm_vm.KVMError, match="network.bridge must be a non-empty bridge"):
            kvm_vm.normalize_definition(_minimal_raw())

    def test_invalid_name(self):
        with pytest.raises(kvm_vm.KVMError, match="vm.name"):
            kvm_vm.normalize_definition({"version": 1, "vm": {"name": "-bad"}})

    def test_unsupported_version(self):
        raw = _minimal_raw()
        raw["version"] = 99
        with pytest.raises(kvm_vm.KVMError, match="Unsupported definition version"):
            kvm_vm.normalize_definition(raw)

    def test_nat_mode(self):
        raw = _minimal_raw(network={"mode": "nat", "libvirt_network": "mynet", "ipv4": {"method": "dhcp"}})
        cfg = kvm_vm.normalize_definition(raw)
        assert cfg["network"]["mode"] == "nat"
        assert cfg["network"]["libvirt_network"] == "mynet"
        assert "bridge" not in cfg["network"]

    def test_bridge_mode_explicit(self):
        raw = _minimal_raw(network={"mode": "bridge", "bridge": "br99", "ipv4": {"method": "dhcp"}})
        cfg = kvm_vm.normalize_definition(raw)
        assert cfg["network"]["mode"] == "bridge"
        assert cfg["network"]["bridge"] == "br99"
        assert "libvirt_network" not in cfg["network"]

    def test_invalid_network_mode(self):
        raw = _minimal_raw(network={"mode": "routed", "ipv4": {"method": "dhcp"}})
        with pytest.raises(kvm_vm.KVMError, match="bridge or nat"):
            kvm_vm.normalize_definition(raw)

    def test_static_ipv4(self):
        raw = _minimal_raw(network={
            "ipv4": {"method": "static", "address": "10.0.0.5/24", "gateway": "10.0.0.1", "dns": ["1.1.1.1"]},
        })
        cfg = kvm_vm.normalize_definition(raw)
        assert cfg["network"]["ipv4"]["method"] == "static"

    def test_static_ipv4_missing_gateway(self):
        raw = _minimal_raw(network={"ipv4": {"method": "static", "address": "10.0.0.5/24"}})
        with pytest.raises(kvm_vm.KVMError, match="gateway"):
            kvm_vm.normalize_definition(raw)

    def test_static_ipv4_invalid_format_chains_cause(self):
        raw = _minimal_raw(network={"ipv4": {"method": "static", "address": "not-an-ip", "gateway": "10.0.0.1"}})
        with pytest.raises(kvm_vm.KVMError) as exc_info:
            kvm_vm.normalize_definition(raw)
        assert isinstance(exc_info.value.__cause__, ValueError)

    def test_clone_disk_gib_none(self):
        raw = _minimal_raw()
        raw["storage"] = {}
        cfg = kvm_vm.normalize_definition(raw, for_clone=True)
        assert cfg["storage"]["disk_gib"] is None

    def test_vcpus_out_of_range(self):
        raw = _minimal_raw()
        raw["vm"]["vcpus"] = 0
        with pytest.raises(kvm_vm.KVMError, match="vcpus"):
            kvm_vm.normalize_definition(raw)

    def test_env_override_name(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_NAME", "envvm01")
        cfg = kvm_vm.normalize_definition(_minimal_raw())
        assert cfg["vm"]["name"] == "envvm01"

    def test_env_override_vcpus(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_VCPUS", "8")
        cfg = kvm_vm.normalize_definition(_minimal_raw())
        assert cfg["vm"]["vcpus"] == 8

    def test_env_override_vcpus_invalid(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_VCPUS", "not-a-number")
        with pytest.raises(kvm_vm.KVMError, match="Invalid KVM_VM_VCPUS"):
            kvm_vm.normalize_definition(_minimal_raw())

    def test_env_override_memory(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_MEMORY", "8192")
        cfg = kvm_vm.normalize_definition(_minimal_raw())
        assert cfg["vm"]["memory_mib"] == 8192

    def test_env_override_memory_mib_alias(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_MEMORY_MIB", "4096")
        cfg = kvm_vm.normalize_definition(_minimal_raw())
        assert cfg["vm"]["memory_mib"] == 4096

    def test_env_override_memory_invalid(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_MEMORY", "128")
        with pytest.raises(kvm_vm.KVMError, match="memory_mib must be >= 256"):
            kvm_vm.normalize_definition(_minimal_raw())

    def test_env_override_disk(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_DISK", "100")
        cfg = kvm_vm.normalize_definition(_minimal_raw())
        assert cfg["storage"]["disk_gib"] == 100

    def test_env_override_disk_clone(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_DISK_GIB", "150")
        raw = _minimal_raw()
        raw["storage"] = {}
        cfg = kvm_vm.normalize_definition(raw, for_clone=True)
        assert cfg["storage"]["disk_gib"] == 150

    def test_env_override_disk_invalid(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_DISK", "0")
        with pytest.raises(kvm_vm.KVMError, match="disk_gib must be >= 1"):
            kvm_vm.normalize_definition(_minimal_raw())

    def test_env_override_os(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_OS", "rocky9")
        cfg = kvm_vm.normalize_definition(_minimal_raw())
        assert cfg["storage"]["image"]["distro"] == "rocky9"
        assert cfg["vm"]["os_variant"] == "rocky9"

    def test_env_override_os_unsupported(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_OS", "nonexistent-distro")
        with pytest.raises(kvm_vm.KVMError, match="Unsupported KVM_VM_OS"):
            kvm_vm.normalize_definition(_minimal_raw())

    def test_env_override_ipv4_dhcp(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_IPV4", "dhcp")
        raw = _minimal_raw(network={
            "ipv4": {"method": "static", "address": "10.0.0.5/24", "gateway": "10.0.0.1"}
        })
        cfg = kvm_vm.normalize_definition(raw)
        assert cfg["network"]["ipv4"]["method"] == "dhcp"
        assert "address" not in cfg["network"]["ipv4"]

    def test_env_override_ipv4_static(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_IPV4", "192.168.10.77/24")
        monkeypatch.setenv("KVM_VM_GATEWAY", "192.168.10.1")
        monkeypatch.setenv("KVM_VM_DNS", "1.1.1.1,8.8.8.8")
        cfg = kvm_vm.normalize_definition(_minimal_raw())
        assert cfg["network"]["ipv4"]["method"] == "static"
        assert cfg["network"]["ipv4"]["address"] == "192.168.10.77/24"
        assert cfg["network"]["ipv4"]["gateway"] == "192.168.10.1"
        assert cfg["network"]["ipv4"]["dns"] == ["1.1.1.1", "8.8.8.8"]

    def test_env_override_ipv4_invalid(self, monkeypatch):
        monkeypatch.setenv("KVM_VM_IPV4", "invalid-ip-string")
        with pytest.raises(kvm_vm.KVMError, match="KVM_VM_IPV4 must be 'dhcp', 'disabled', or an IP interface with CIDR"):
            kvm_vm.normalize_definition(_minimal_raw())


# --- resolve_ssh_keys() & resolve_file_path() ---

class TestResolveFilePath:
    def test_absolute_path(self):
        p = kvm_vm.resolve_file_path("/etc/ssh/id.pub")
        assert p == Path("/etc/ssh/id.pub")

    def test_relative_path_with_base(self, tmp_path):
        p = kvm_vm.resolve_file_path("keys/id.pub", tmp_path)
        assert p == tmp_path / "keys" / "id.pub"

    def test_tilde_without_sudo(self, monkeypatch):
        monkeypatch.delenv("SUDO_USER", raising=False)
        p = kvm_vm.resolve_file_path("~/.ssh/id_ed25519.pub")
        assert p == Path("~/.ssh/id_ed25519.pub").expanduser()

    def test_tilde_with_sudo_user_pwd(self, monkeypatch, tmp_path):
        monkeypatch.setenv("SUDO_USER", "mockuser")
        fake_home = tmp_path / "home" / "mockuser"
        fake_home.mkdir(parents=True)

        mock_pwnam = MagicMock()
        mock_pwnam.pw_dir = str(fake_home)
        mock_pwd = MagicMock()
        mock_pwd.getpwnam.return_value = mock_pwnam

        monkeypatch.setattr(kvm_vm, "pwd", mock_pwd)
        p = kvm_vm.resolve_file_path("~/.ssh/id_ed25519.pub")
        assert p == fake_home / ".ssh" / "id_ed25519.pub"

    def test_tilde_with_sudo_user_pwd_missing_fallback(self, monkeypatch, tmp_path):
        monkeypatch.setenv("SUDO_USER", "mockuser")
        fake_home = tmp_path / "mockuser"
        fake_home.mkdir()
        monkeypatch.setattr(kvm_vm, "pwd", None)

        with patch("os.path.expanduser", return_value=str(fake_home)):
            p = kvm_vm.resolve_file_path("~/.ssh/id_ed25519.pub")
            assert p == fake_home / ".ssh" / "id_ed25519.pub"

    def test_explicit_user_tilde_ignores_sudo(self, monkeypatch, tmp_path):
        monkeypatch.setenv("SUDO_USER", "alice")
        expected = tmp_path / "bob" / ".ssh" / "id.pub"
        with patch.object(Path, "expanduser", autospec=True, return_value=expected) as expanduser:
            p = kvm_vm.resolve_file_path("~bob/.ssh/id.pub")
        assert p == expected
        expanduser.assert_called_once_with(Path("~bob/.ssh/id.pub"))


class TestResolveSshKeys:
    def test_literal_key(self, tmp_path):
        keys = kvm_vm.resolve_ssh_keys(["ssh-ed25519 AAAA... test"], tmp_path)
        assert keys == ["ssh-ed25519 AAAA... test"]

    def test_file_key(self, tmp_path):
        pub = tmp_path / "id.pub"
        pub.write_text("ssh-ed25519 AAAA... fromfile\n# comment\n\n", encoding="utf-8")
        keys = kvm_vm.resolve_ssh_keys([f"file:{pub}"], tmp_path)
        assert keys == ["ssh-ed25519 AAAA... fromfile"]

    def test_tilde_ssh_key_sudo_user(self, monkeypatch, tmp_path):
        monkeypatch.setenv("SUDO_USER", "mockuser")
        fake_home = tmp_path / "home" / "mockuser"
        ssh_dir = fake_home / ".ssh"
        ssh_dir.mkdir(parents=True)
        key_file = ssh_dir / "id_ed25519.pub"
        key_file.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI... mock@test\n", encoding="utf-8")

        mock_pwnam = MagicMock()
        mock_pwnam.pw_dir = str(fake_home)
        mock_pwd = MagicMock()
        mock_pwd.getpwnam.return_value = mock_pwnam
        monkeypatch.setattr(kvm_vm, "pwd", mock_pwd)

        keys = kvm_vm.resolve_ssh_keys(["file:~/.ssh/id_ed25519.pub"], tmp_path)
        assert keys == ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI... mock@test"]

    def test_missing_file(self, tmp_path):
        with pytest.raises(kvm_vm.KVMError, match="not found"):
            kvm_vm.resolve_ssh_keys(["file:/nonexistent/key.pub"], tmp_path)

    def test_permission_error(self, tmp_path, monkeypatch):
        pub = tmp_path / "id.pub"
        pub.write_text("ssh-ed25519 AAAA... fromfile\n", encoding="utf-8")

        def mock_read_text(*args, **kwargs):
            raise PermissionError("Access denied")

        monkeypatch.setattr(Path, "read_text", mock_read_text)
        with pytest.raises(kvm_vm.KVMError, match="Permission denied"):
            kvm_vm.resolve_ssh_keys([f"file:{pub}"], tmp_path)

    def test_non_ssh_key_rejected(self, tmp_path):
        with pytest.raises(kvm_vm.KVMError, match="does not look like"):
            kvm_vm.resolve_ssh_keys(["not-a-real-key"], tmp_path)

    def test_relative_file(self, tmp_path):
        pub = tmp_path / "keys" / "id.pub"
        pub.parent.mkdir()
        pub.write_text("ssh-rsa AAAA... reltest\n", encoding="utf-8")
        keys = kvm_vm.resolve_ssh_keys(["file:keys/id.pub"], tmp_path)
        assert keys == ["ssh-rsa AAAA... reltest"]



# --- download() ---

class TestDownload:
    def test_download_success(self, tmp_path):
        fake_content = b"cloud-image-bytes"
        mock_resp = MagicMock()
        mock_resp.headers = {"Content-Length": str(len(fake_content))}
        mock_resp.read.side_effect = [fake_content, b""]
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = False

        dst = tmp_path / "base.qcow2"
        with patch("kvm_vm.urllib.request.urlopen", return_value=mock_resp):
            kvm_vm.download("https://example.com/base.qcow2", dst, retries=1)

        assert dst.exists()
        assert dst.read_bytes() == fake_content

    def test_download_retry_success(self, tmp_path):
        fake_content = b"cloud-image-bytes"
        mock_resp = MagicMock()
        mock_resp.headers = {"Content-Length": str(len(fake_content))}
        mock_resp.read.side_effect = [fake_content, b""]
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = False

        dst = tmp_path / "base.qcow2"
        # First attempt raises URLError, second succeeds
        with patch("kvm_vm.urllib.request.urlopen", side_effect=[urllib.error.URLError("connection reset"), mock_resp]):
            kvm_vm.download("https://example.com/base.qcow2", dst, retries=2)

        assert dst.exists()
        assert dst.read_bytes() == fake_content

    def test_download_exhaustion_raises(self, tmp_path):
        dst = tmp_path / "base.qcow2"
        with patch("kvm_vm.urllib.request.urlopen", side_effect=urllib.error.URLError("timeout")):
            with pytest.raises(kvm_vm.KVMError, match="Download failed after 2 attempt"):
                kvm_vm.download("https://example.com/base.qcow2", dst, retries=2)


def test_url_cache_does_not_replace_a_distro_image(tmp_path, monkeypatch):
    monkeypatch.setattr(kvm_vm, "BASE_DIR", tmp_path)
    official = tmp_path / "ubuntu-24.04-server-cloudimg-amd64.img"
    official.write_bytes(b"official")
    url = "https://attacker.example/ubuntu-24.04-server-cloudimg-amd64.img"

    def fake_download(src, dst, **kwargs):
        dst.write_bytes(b"poison")

    monkeypatch.setattr(kvm_vm, "download", fake_download)
    monkeypatch.setattr(kvm_vm, "qemu_img_info", lambda path, **kwargs: {"format": "qcow2"})
    cfg = {"storage": {"image": {"url": url, "sha256": kvm_vm.hashlib.sha256(b"poison").hexdigest()}}}
    cached = kvm_vm.acquire_base_image(cfg, True)
    assert cached != official
    assert official.read_bytes() == b"official"
    assert cached.read_bytes() == b"poison"
    assert cached.name == kvm_vm.url_cache_name(url)


def test_hash_mismatch_leaves_the_cached_image(tmp_path, monkeypatch):
    monkeypatch.setattr(kvm_vm, "BASE_DIR", tmp_path)
    url = "https://example.com/custom.qcow2"
    cache = tmp_path / kvm_vm.url_cache_name(url)
    cache.write_bytes(b"previous")

    def fake_download(src, dst, **kwargs):
        dst.write_bytes(b"poison")

    monkeypatch.setattr(kvm_vm, "download", fake_download)
    cfg = {"storage": {"image": {"url": url, "sha256": kvm_vm.hashlib.sha256(b"previous").hexdigest()}}}
    with pytest.raises(kvm_vm.KVMError, match="SHA256 mismatch"):
        kvm_vm.acquire_base_image(cfg, True)
    assert cache.read_bytes() == b"previous"
    assert not (tmp_path / (cache.name + ".incoming")).exists()


# --- build_parser() ---

class TestParser:
    def test_dry_run_flags(self):
        parser = kvm_vm.build_parser()

        args_create = parser.parse_args(["create", "myvm.yaml", "--dry-run"])
        assert args_create.dry_run is True

        args_clone = parser.parse_args(["clone", "src01", "myvm.yaml", "--dry-run"])
        assert args_clone.dry_run is True

        args_create_default = parser.parse_args(["create", "myvm.yaml"])
        assert args_create_default.dry_run is False
        assert args_create_default.yes is False
        assert parser.parse_args(["create", "myvm.yaml", "--yes"]).yes is True

        args_reinstall = parser.parse_args(["reinstall", "myvm", "--dry-run"])
        assert args_reinstall.dry_run is True
        assert args_reinstall.name == "myvm"

        args_reinstall_opts = parser.parse_args([
            "reinstall", "myvm", "--os", "debian13", "--os-variant", "debian13",
            "--refresh-image", "--no-start", "--force", "--yes"
        ])
        assert args_reinstall_opts.os == "debian13"
        assert args_reinstall_opts.os_variant == "debian13"
        assert args_reinstall_opts.refresh_image is True
        assert args_reinstall_opts.no_start is True
        assert args_reinstall_opts.force is True
        assert args_reinstall_opts.yes is True

    def test_reinstall_mutually_exclusive_os(self):
        parser = kvm_vm.build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["reinstall", "myvm", "--os", "debian13", "--image-url", "https://example.com/img.qcow2"])

    def test_version(self, capsys):
        assert kvm_vm.VERSION == "3.1.0"
        with pytest.raises(SystemExit) as exc:
            kvm_vm.build_parser().parse_args(["--version"])
        assert exc.value.code == 0
        assert capsys.readouterr().out == f"kvm-vm {kvm_vm.VERSION}\n"


# --- sysprep compatibility verification ---

class TestSysprepCompatibility:
    def test_selected_sysprep_ops_missing_critical(self):
        with patch("kvm_vm.supported_sysprep_ops", return_value=["random-seed"]):
            with pytest.raises(kvm_vm.KVMError, match="missing critical operation"):
                kvm_vm.selected_sysprep_ops()

    def test_selected_sysprep_ops_filters(self):
        with patch("kvm_vm.supported_sysprep_ops", return_value=["machine-id", "ssh-hostkeys", "extra-unknown"]):
            ops = kvm_vm.selected_sysprep_ops()
            assert ops == ["machine-id", "ssh-hostkeys"]

    def test_verify_sysprep_compatibility_success(self, tmp_path):
        fake_disk = tmp_path / "test.qcow2"
        fake_disk.touch()
        with patch("kvm_vm.supported_sysprep_ops", return_value=["machine-id", "ssh-hostkeys"]), \
             patch("kvm_vm.run") as mock_run:
            kvm_vm.verify_sysprep_compatibility(fake_disk)
            mock_run.assert_called_once()
            args, kwargs = mock_run.call_args
            cmd = args[0]
            assert cmd[0] == "virt-sysprep"
            assert "--dry-run" in cmd
            assert str(fake_disk) in cmd
            assert kwargs.get("capture") is True

    def test_verify_sysprep_compatibility_failure_raises(self, tmp_path):
        fake_disk = tmp_path / "test.qcow2"
        fake_disk.touch()
        exc = subprocess.CalledProcessError(1, ["virt-sysprep"], stderr="no operating system found")
        with patch("kvm_vm.supported_sysprep_ops", return_value=["machine-id", "ssh-hostkeys"]), \
             patch("kvm_vm.run", side_effect=exc):
            with pytest.raises(kvm_vm.KVMError, match="not compatible with virt-sysprep: no operating system found"):
                kvm_vm.verify_sysprep_compatibility(fake_disk)


# --- cloud seed generator ---

class TestCloudSeed:
    def test_find_cloud_seed_generator_priority(self):
        with patch("kvm_vm.shutil.which") as mock_which:
            mock_which.side_effect = lambda cmd: "/usr/bin/" + cmd if cmd in ("cloud-localds", "genisoimage") else None
            assert kvm_vm.find_cloud_seed_generator() == "cloud-localds"

    def test_find_cloud_seed_generator_fallback_genisoimage(self):
        with patch("kvm_vm.shutil.which") as mock_which:
            mock_which.side_effect = lambda cmd: "/usr/bin/" + cmd if cmd in ("genisoimage", "xorriso") else None
            assert kvm_vm.find_cloud_seed_generator() == "genisoimage"

    def test_find_cloud_seed_generator_fallback_xorriso(self):
        with patch("kvm_vm.shutil.which") as mock_which:
            mock_which.side_effect = lambda cmd: "/usr/bin/xorriso" if cmd == "xorriso" else None
            assert kvm_vm.find_cloud_seed_generator() == "xorriso"

    def test_find_cloud_seed_generator_none(self):
        with patch("kvm_vm.shutil.which", return_value=None):
            assert kvm_vm.find_cloud_seed_generator() is None

    def test_require_cloud_seed_generator_raises_when_missing(self):
        with patch("kvm_vm.shutil.which", return_value=None):
            with pytest.raises(kvm_vm.KVMError, match="Missing cloud-init ISO generator"):
                kvm_vm.require_cloud_seed_generator()

    def test_build_cloud_seed_cmd_cloud_localds(self, tmp_path):
        seed = tmp_path / "seed.img"
        ud = tmp_path / "user-data"
        md = tmp_path / "meta-data"
        nc = tmp_path / "network-config"
        cmd = kvm_vm.build_cloud_seed_cmd("cloud-localds", seed, ud, md, nc)
        assert cmd == ["cloud-localds", "--network-config", str(nc), str(seed), str(ud), str(md)]

    def test_build_cloud_seed_cmd_genisoimage(self, tmp_path):
        seed = tmp_path / "seed.img"
        ud = tmp_path / "user-data"
        md = tmp_path / "meta-data"
        nc = tmp_path / "network-config"
        cmd = kvm_vm.build_cloud_seed_cmd("genisoimage", seed, ud, md, nc)
        assert cmd[0] == "genisoimage"
        assert "-quiet" in cmd
        assert "-volid" in cmd and "cidata" in cmd
        assert "-graft-points" in cmd
        assert f"user-data={ud}" in cmd
        assert f"meta-data={md}" in cmd
        assert f"network-config={nc}" in cmd

    def test_build_cloud_seed_cmd_xorriso(self, tmp_path):
        seed = tmp_path / "seed.img"
        ud = tmp_path / "user-data"
        md = tmp_path / "meta-data"
        nc = tmp_path / "network-config"
        cmd = kvm_vm.build_cloud_seed_cmd("xorriso", seed, ud, md, nc)
        assert cmd[:3] == ["xorriso", "-as", "mkisofs"]
        assert "-quiet" in cmd
        assert "-volid" in cmd and "cidata" in cmd
        assert f"user-data={ud}" in cmd

    def test_build_cloud_seed_cmd_unsupported(self, tmp_path):
        seed = tmp_path / "seed.img"
        ud = tmp_path / "user-data"
        md = tmp_path / "meta-data"
        nc = tmp_path / "network-config"
        with pytest.raises(kvm_vm.KVMError, match="Unsupported cloud-init generator"):
            kvm_vm.build_cloud_seed_cmd("unknown-tool", seed, ud, md, nc)

    def test_create_cloud_seed_unlinks_existing_and_restores_selinux(self, tmp_path):
        seed = tmp_path / "seed.img"
        seed.touch()
        ud = tmp_path / "user-data"
        md = tmp_path / "meta-data"
        nc = tmp_path / "network-config"

        with patch("kvm_vm.require_cloud_seed_generator", return_value="genisoimage"), \
             patch("kvm_vm.run") as mock_run, \
             patch("kvm_vm.restore_selinux") as mock_selinux:
            kvm_vm.create_cloud_seed(seed, ud, md, nc)
            assert not seed.exists()
            mock_run.assert_called_once()
            mock_selinux.assert_called_once_with([seed])


class TestSshPortCommand:
    MODES = ["socket-active", "socket-enabled", "ssh", "sshd"]
    MAIN = "#Port 22\nPort 2200\nInclude sshd_config.d/*.conf\nPasswordAuthentication no\nMatch User admin\n    X11Forwarding no\n"
    SNIPPET = "  pOrT=2201\nPermitRootLogin no\n"
    OVERRIDE = "[Socket]\nListenStream=\nListenStream=0.0.0.0:2222\nListenStream=[::]:2222\nBindIPv6Only=ipv6-only\n"

    @staticmethod
    def make_guest(tmp_path, mode, main=MAIN, snippet=SNIPPET, valid_config=True, restart_fails=False):
        """Lay out a fake guest root with mocked systemctl and sshd that log calls.

        With restart_fails, restarting SSH fails while it is set to port 2222,
        as when SELinux or another service blocks the port.
        """
        fail = "yes" if restart_fails else "no"
        if not shutil.which("sh"):
            pytest.skip("POSIX shell required to execute guest provisioning commands")
        ssh_dir = tmp_path / "ssh"
        (ssh_dir / "sshd_config.d").mkdir(parents=True)
        (ssh_dir / "sshd_config").write_text(main, encoding="utf-8")
        (ssh_dir / "sshd_config.d" / "custom.conf").write_text(snippet, encoding="utf-8")
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        systemctl = bin_dir / "systemctl"
        systemctl.write_text(f"""#!/bin/sh
printf '%s\\n' "$*" >> calls
case "$*" in
    'is-active --quiet ssh.socket') [ '{mode}' = socket-active ] ;;
    'is-enabled --quiet ssh.socket') [ '{mode}' = socket-enabled ] ;;
    'show -p LoadState --value ssh.service')
        if [ '{mode}' = sshd ]; then echo not-found; else echo loaded; fi ;;
    'restart ssh.socket') [ '{fail}' = no ] || ! grep -qs ':2222' system/ssh.socket.d/zz-kvm-vm-port.conf ;;
    'restart '*) [ '{fail}' = no ] || ! grep -qs '^Port 2222' ssh/sshd_config ;;
    *) exit 0 ;;
esac
""", encoding="utf-8")
        sshd = bin_dir / "sshd"
        sshd.write_text(f"#!/bin/sh\nprintf '%s\\n' \"sshd $*\" >> calls\n[ -d ./run/sshd ] || exit 2\nexit {0 if valid_config else 1}\n", encoding="utf-8")
        systemctl.chmod(0o755)
        sshd.chmod(0o755)

    @staticmethod
    def restart_calls(mode):
        if mode.startswith("socket"):
            return ["daemon-reload", "restart ssh.socket", "try-restart ssh.service"]
        return [f"restart {mode}.service"]

    @staticmethod
    def run_command(tmp_path, port):
        command = kvm_vm.ssh_port_command(port)
        command = command.replace("/etc/ssh/", "./ssh/").replace("/etc/systemd/system/", "./system/").replace("/usr/sbin/sshd", "./bin/sshd").replace("/run/sshd", "./run/sshd")
        script = tmp_path / "provision.sh"
        # Write bytes so Windows keeps LF line endings, which dash requires.
        script.write_bytes(('PATH="$PWD/bin:$PATH"\nexport PATH\n' + command).encode("utf-8"))
        return subprocess.run([shutil.which("sh"), script.name], text=True, cwd=tmp_path, capture_output=True)

    @staticmethod
    def calls(tmp_path):
        log = tmp_path / "calls"
        return log.read_text(encoding="utf-8").splitlines() if log.exists() else []

    @staticmethod
    def actions(tmp_path):
        """Calls that validate or change the running listener, without state queries."""
        return [c for c in TestSshPortCommand.calls(tmp_path) if c == "sshd -t" or c == "daemon-reload" or "restart" in c]

    @pytest.mark.parametrize("mode", MODES)
    def test_replaces_old_ports_and_restarts_listener(self, tmp_path, mode):
        self.make_guest(tmp_path, mode)
        # Running twice verifies that a cloned/reprovisioned guest remains idempotent.
        for _ in range(2):
            assert self.run_command(tmp_path, 2222).returncode == 0
        assert (tmp_path / "ssh/sshd_config").read_text(encoding="utf-8") == "Port 2222\n" + self.MAIN.replace("Port 2200\n", "")
        assert (tmp_path / "ssh/sshd_config.d/custom.conf").read_text(encoding="utf-8") == "PermitRootLogin no\n"
        assert self.actions(tmp_path) == (["sshd -t"] + self.restart_calls(mode)) * 2
        override = tmp_path / "system/ssh.socket.d/zz-kvm-vm-port.conf"
        if mode.startswith("socket"):
            assert override.read_text(encoding="utf-8") == self.OVERRIDE
        else:
            assert not override.exists()

    @pytest.mark.parametrize("mode", MODES)
    @pytest.mark.parametrize("failure", ["invalid-config", "restart"])
    @pytest.mark.parametrize("had_dropin", [False, True])
    def test_failure_restores_previous_config(self, tmp_path, mode, failure, had_dropin):
        self.make_guest(tmp_path, mode, valid_config=failure != "invalid-config", restart_fails=failure == "restart")
        dropin = tmp_path / "system/ssh.socket.d/zz-kvm-vm-port.conf"
        old_dropin = self.OVERRIDE.replace("2222", "2200")
        if had_dropin:
            # A clone of a guest that kvm-vm already moved to another port.
            dropin.parent.mkdir(parents=True)
            dropin.write_text(old_dropin, encoding="utf-8")

        result = self.run_command(tmp_path, 2222)

        assert result.returncode != 0
        assert "kvm-vm: could not move SSH to port 2222; restoring the previous SSH configuration" in result.stderr
        assert (tmp_path / "ssh/sshd_config").read_text(encoding="utf-8") == self.MAIN
        assert (tmp_path / "ssh/sshd_config.d/custom.conf").read_text(encoding="utf-8") == self.SNIPPET
        if had_dropin:
            assert dropin.read_text(encoding="utf-8") == old_dropin
        else:
            assert not dropin.exists()
        restart = self.restart_calls(mode)
        if failure == "invalid-config":
            # The listener never changed, but restarting it again is harmless.
            assert self.actions(tmp_path) == ["sshd -t"] + restart
        else:
            # The new port fails to start; the restored files start the old listener.
            failed = restart[:2] if mode.startswith("socket") else restart
            assert self.actions(tmp_path) == ["sshd -t"] + failed + restart

    @pytest.mark.parametrize("mode", MODES)
    def test_default_port_removes_kvm_vm_settings(self, tmp_path, mode):
        """A clone that targets port 22 drops the source guest's custom port."""
        self.make_guest(tmp_path, mode)
        assert self.run_command(tmp_path, 2222).returncode == 0
        (tmp_path / "calls").unlink()
        assert self.run_command(tmp_path, 22).returncode == 0
        assert (tmp_path / "ssh/sshd_config").read_text(encoding="utf-8") == self.MAIN.replace("Port 2200\n", "")
        assert (tmp_path / "ssh/sshd_config.d/custom.conf").read_text(encoding="utf-8") == "PermitRootLogin no\n"
        assert not (tmp_path / "system/ssh.socket.d/zz-kvm-vm-port.conf").exists()
        assert self.actions(tmp_path) == ["sshd -t"] + self.restart_calls(mode)

    @pytest.mark.parametrize("mode", MODES)
    def test_failed_reset_keeps_custom_port(self, tmp_path, mode):
        self.make_guest(tmp_path, mode)
        assert self.run_command(tmp_path, 2222).returncode == 0
        before = {p: p.read_text(encoding="utf-8") for p in tmp_path.glob("s*/**/*") if p.is_file()}
        (tmp_path / "bin/sshd").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        (tmp_path / "calls").unlink()

        result = self.run_command(tmp_path, 22)

        assert result.returncode != 0
        assert "could not move SSH to port 22" in result.stderr
        assert {p: p.read_text(encoding="utf-8") for p in tmp_path.glob("s*/**/*") if p.is_file()} == before
        assert self.actions(tmp_path) == self.restart_calls(mode)

    @pytest.mark.parametrize("mode", MODES)
    def test_default_port_leaves_unchanged_guest_untouched(self, tmp_path, mode):
        main = "#Port 22\nPasswordAuthentication no\n"
        snippet = "PermitRootLogin no\n"
        self.make_guest(tmp_path, mode, main=main, snippet=snippet)
        assert self.run_command(tmp_path, 22).returncode == 0
        assert (tmp_path / "ssh/sshd_config").read_text(encoding="utf-8") == main
        assert (tmp_path / "ssh/sshd_config.d/custom.conf").read_text(encoding="utf-8") == snippet
        assert not (tmp_path / "system").exists()
        assert self.calls(tmp_path) == []


class TestMakeCloudFiles:
    @pytest.mark.parametrize("user", ["admin", "sysadmin"])
    def test_user_has_explicit_primary_group(self, tmp_path, monkeypatch, user):
        monkeypatch.setattr(kvm_vm, "CLOUD_DIR", tmp_path / "cloud-init")
        raw = _minimal_raw()
        raw["cloud_init"]["user"] = user
        cfg = kvm_vm.normalize_definition(raw)
        with patch("kvm_vm.create_cloud_seed", side_effect=lambda seed, *args: seed.touch()):
            ud, _, _, _ = kvm_vm.make_cloud_files(cfg, tmp_path)
        data = kvm_vm.yaml.safe_load(ud.read_text(encoding="utf-8"))
        assert data["users"][0]["primary_group"] == user
        assert user in data["users"][0]["groups"]

    @pytest.mark.parametrize("distro,enabled", [("rocky9", True), ("almalinux8", True), ("debian12", False)])
    def test_network_boot_events(self, tmp_path, monkeypatch, distro, enabled):
        monkeypatch.setattr(kvm_vm, "CLOUD_DIR", tmp_path / "cloud")
        raw = _minimal_raw(storage={"image": {"distro": distro}})
        raw["network"].update(mode="bridge", bridge="br0")
        cfg = kvm_vm.normalize_definition(raw)
        with patch("kvm_vm.create_cloud_seed", side_effect=lambda seed, *args: seed.touch()):
            user, _, _, _ = kvm_vm.make_cloud_files(cfg, tmp_path)
        files = kvm_vm.yaml.safe_load(user.read_text()).get("write_files", [])
        assert bool(files) == enabled
        if enabled:
            assert files[0]["path"] == "/etc/cloud/cloud.cfg.d/91-kvm-vm-network.cfg"
            assert kvm_vm.yaml.safe_load(files[0]["content"])["updates"]["network"]["when"] == ["boot-new-instance", "boot"]

    @staticmethod
    def make_user_data(tmp_path, monkeypatch, port, **kwargs):
        monkeypatch.setattr(kvm_vm, "CLOUD_DIR", tmp_path / "cloud-init")
        raw = _minimal_raw()
        raw["cloud_init"]["runcmd"] = [["echo", "user command"]]
        if port is not None:
            raw["cloud_init"]["ssh_port"] = port
        cfg = kvm_vm.normalize_definition(raw)
        if port is None:
            # Older stored definitions do not have the new field.
            cfg["cloud_init"].pop("ssh_port")
        with patch("kvm_vm.create_cloud_seed", side_effect=lambda seed, *args: seed.touch()):
            ud, _, _, _ = kvm_vm.make_cloud_files(cfg, tmp_path, **kwargs)
        assert cfg["cloud_init"]["runcmd"] == [["echo", "user command"]]
        return kvm_vm.yaml.safe_load(ud.read_text(encoding="utf-8"))

    @pytest.mark.parametrize("reset_ssh_port", [False, True])
    def test_custom_ssh_port_provisioning(self, tmp_path, monkeypatch, reset_ssh_port):
        data = self.make_user_data(tmp_path, monkeypatch, 2222, reset_ssh_port=reset_ssh_port)
        assert data["ssh_pwauth"] is False
        assert data["disable_root"] is True
        assert data["runcmd"][0] == ["echo", "user command"]
        assert data["runcmd"][1] == ["systemctl", "enable", "--now", "qemu-guest-agent"]
        command = data["runcmd"][-1]
        assert command[:2] == ["sh", "-c"]
        assert command[2] == kvm_vm.ssh_port_command(2222)
        assert "port=2222\n" in command[2]
        assert "ListenStream=0.0.0.0:%s" in command[2]
        assert "ListenStream=[::]:%s" in command[2]
        assert "BindIPv6Only=ipv6-only" in command[2]
        assert "ListenStream=\\nListenStream=" in command[2]
        # TestSshPortCommand executes the command to check call order.
        assert "systemctl restart ssh.socket" in command[2]
        assert "systemctl restart ssh.service" in command[2]
        assert "systemctl restart sshd.service" in command[2]

    @pytest.mark.parametrize("port", [None, 22])
    def test_default_ssh_port_leaves_fresh_image_alone(self, tmp_path, monkeypatch, port):
        data = self.make_user_data(tmp_path, monkeypatch, port)
        assert data["runcmd"] == [["echo", "user command"], ["systemctl", "enable", "--now", "qemu-guest-agent"]]

    @pytest.mark.parametrize("port", [None, 22])
    def test_default_ssh_port_resets_cloned_disk(self, tmp_path, monkeypatch, port):
        data = self.make_user_data(tmp_path, monkeypatch, port, reset_ssh_port=True)
        assert data["runcmd"][:2] == [["echo", "user command"], ["systemctl", "enable", "--now", "qemu-guest-agent"]]
        assert data["runcmd"][2] == ["sh", "-c", kvm_vm.ssh_port_command(22)]
        assert len(data["runcmd"]) == 3

    def test_clone_resets_ssh_port(self, tmp_path):
        def_file = tmp_path / "clone01.yaml"
        kvm_vm.yaml_dump(def_file, _minimal_raw(vm={"name": "clone01"}))
        src_disk = tmp_path / "src01.qcow2"
        src_disk.touch()
        args = MagicMock()
        args.source = "src01"
        args.definition = str(def_file)
        args.dry_run = False
        args.no_start = False

        with patch("kvm_vm.VM_DIR", tmp_path), \
             patch("kvm_vm.CLOUD_DIR", tmp_path), \
             patch("kvm_vm.require_commands"), \
             patch("kvm_vm.require_cloud_seed_generator"), \
             patch("kvm_vm.ensure_dirs"), \
             patch("kvm_vm.domain_exists", side_effect=lambda name: name == "src01"), \
             patch("kvm_vm.domain_state", return_value="shut off"), \
             patch("kvm_vm.load_state", side_effect=lambda name: {"disk": str(src_disk)} if name == "src01" else None), \
             patch("kvm_vm.validate_network_attachment"), \
             patch("kvm_vm.existing_macs", return_value=set()), \
             patch("kvm_vm.verify_sysprep_compatibility"), \
             patch("kvm_vm.make_disk_from_clone", side_effect=lambda src, dst, size: dst.touch()), \
             patch("kvm_vm.restore_selinux"), \
             patch("kvm_vm.sysprep_clone_disk"), \
             patch("kvm_vm.make_cloud_files", return_value=(None, None, None, "iid-123")) as mock_cloud, \
             patch("kvm_vm.define_vm"), \
             patch("kvm_vm.subprocess.run", side_effect=lambda cmd, **kw: lifecycle_probe(cmd, src_disk, **kw)), \
             patch("kvm_vm.save_state"):
            assert kvm_vm.cmd_clone(args) == 0

        # The copied disk may still carry the source guest's SSH port.
        assert mock_cloud.call_args.kwargs == {"reset_ssh_port": True, "new_directory": True}

    def test_static_ipv4_uses_cidr_default_route(self, tmp_path, monkeypatch):
        monkeypatch.setattr(kvm_vm, "CLOUD_DIR", tmp_path / "cloud-init")
        raw = _minimal_raw(
            network={
                "mode": "bridge",
                "bridge": "br0",
                "mac": "52:54:00:11:22:33",
                "ipv4": {
                    "method": "static",
                    "address": "192.168.10.50/24",
                    "gateway": "192.168.10.1",
                    "dns": ["8.8.8.8"],
                },
            }
        )
        cfg = kvm_vm.normalize_definition(raw)
        with patch("kvm_vm.create_cloud_seed", side_effect=lambda seed, *args: seed.touch()):
            ud, md, nc, iid = kvm_vm.make_cloud_files(cfg, tmp_path)

        import yaml
        net_data = yaml.safe_load(nc.read_text(encoding="utf-8"))
        assert net_data["version"] == 2
        eth0 = net_data["ethernets"]["eth0"]
        assert eth0["dhcp4"] is False
        assert eth0["addresses"] == ["192.168.10.50/24"]
        # Must be 0.0.0.0/0 rather than 'default' so cloud-init's NetworkState parser accepts it
        assert eth0["routes"] == [{"to": "0.0.0.0/0", "via": "192.168.10.1"}]
        assert eth0["nameservers"]["addresses"] == ["8.8.8.8"]

    def test_static_ipv6_uses_cidr_default_route(self, tmp_path, monkeypatch):
        monkeypatch.setattr(kvm_vm, "CLOUD_DIR", tmp_path / "cloud-init")
        raw = _minimal_raw(
            network={
                "mode": "bridge",
                "bridge": "br0",
                "mac": "52:54:00:11:22:33",
                "ipv4": {"method": "disabled"},
                "ipv6": {
                    "method": "static",
                    "address": "2001:db8::10/64",
                    "gateway": "2001:db8::1",
                },
            }
        )
        cfg = kvm_vm.normalize_definition(raw)
        with patch("kvm_vm.create_cloud_seed", side_effect=lambda seed, *args: seed.touch()):
            ud, md, nc, iid = kvm_vm.make_cloud_files(cfg, tmp_path)

        import yaml
        net_data = yaml.safe_load(nc.read_text(encoding="utf-8"))
        eth0 = net_data["ethernets"]["eth0"]
        assert eth0["dhcp4"] is False
        assert eth0["dhcp6"] is False
        assert eth0["addresses"] == ["2001:db8::10/64"]
        assert eth0["routes"] == [{"to": "::/0", "via": "2001:db8::1"}]

    def test_dhcp_network_config(self, tmp_path, monkeypatch):
        monkeypatch.setattr(kvm_vm, "CLOUD_DIR", tmp_path / "cloud-init")
        raw = _minimal_raw(
            network={
                "mode": "nat",
                "libvirt_network": "default",
                "mac": "52:54:00:11:22:33",
                "ipv4": {"method": "dhcp"},
            }
        )
        cfg = kvm_vm.normalize_definition(raw)
        with patch("kvm_vm.create_cloud_seed", side_effect=lambda seed, *args: seed.touch()):
            ud, md, nc, iid = kvm_vm.make_cloud_files(cfg, tmp_path)

        import yaml
        net_data = yaml.safe_load(nc.read_text(encoding="utf-8"))
        eth0 = net_data["ethernets"]["eth0"]
        assert eth0["dhcp4"] is True
        assert "routes" not in eth0


# --- reinstall tests ---


class TestApplyOsOverride:
    def test_distro_override(self):
        raw = _minimal_raw()
        kvm_vm.apply_os_override(raw, os_arg="debian13")
        assert raw["storage"]["image"]["distro"] == "debian13"
        assert raw["storage"]["image"]["url"] is None
        assert raw["storage"]["image"]["path"] is None
        assert raw["vm"]["os_variant"] == "debian13"

    def test_url_override(self):
        raw = _minimal_raw()
        kvm_vm.apply_os_override(raw, os_arg="https://example.com/noble.img")
        assert raw["storage"]["image"]["url"] == "https://example.com/noble.img"
        assert raw["storage"]["image"]["distro"] is None
        assert raw["storage"]["image"]["path"] is None

    def test_local_file_override(self, tmp_path):
        img = tmp_path / "base.qcow2"
        img.touch()
        raw = _minimal_raw()
        kvm_vm.apply_os_override(raw, os_arg=str(img))
        assert raw["storage"]["image"]["path"] == str(img.resolve())
        assert raw["storage"]["image"]["distro"] is None

    def test_unsupported_distro_raises(self):
        raw = _minimal_raw()
        with pytest.raises(kvm_vm.KVMError, match="Unsupported OS or distro"):
            kvm_vm.apply_os_override(raw, os_arg="unknown-distro")

    def test_missing_image_file_raises(self):
        raw = _minimal_raw()
        with pytest.raises(kvm_vm.KVMError, match="Base image not found"):
            kvm_vm.apply_os_override(raw, os_arg="/nonexistent/dir/custom.qcow2")

    def test_image_url_flag(self):
        raw = _minimal_raw()
        kvm_vm.apply_os_override(raw, image_url="https://example.com/cloud.qcow2")
        assert raw["storage"]["image"]["url"] == "https://example.com/cloud.qcow2"
        assert raw["storage"]["image"]["distro"] is None

    def test_image_path_flag_missing_raises(self):
        raw = _minimal_raw()
        with pytest.raises(kvm_vm.KVMError, match="Base image not found"):
            kvm_vm.apply_os_override(raw, image_path="/nonexistent/cloud.qcow2")

    def test_os_variant_flag(self):
        raw = _minimal_raw()
        kvm_vm.apply_os_override(raw, os_variant="centos-stream9")
        assert raw["vm"]["os_variant"] == "centos-stream9"

    def test_no_override_leaves_original(self):
        raw = _minimal_raw()
        orig_distro = raw["storage"]["image"]["distro"]
        kvm_vm.apply_os_override(raw)
        assert raw["storage"]["image"]["distro"] == orig_distro


class TestConfirmReinstall:
    def test_confirm_yes(self):
        kvm_vm.confirm_reinstall("web01", yes=True)

    def test_confirm_non_interactive_raises(self):
        with patch("sys.stdin.isatty", return_value=False):
            with pytest.raises(kvm_vm.KVMError, match="Refusing destructive reinstall without --yes in non-interactive mode"):
                kvm_vm.confirm_reinstall("web01", yes=False)

    def test_confirm_interactive_success(self):
        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input", return_value="web01"):
            kvm_vm.confirm_reinstall("web01", yes=False)

    def test_confirm_interactive_cancelled(self):
        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input", return_value="no"):
            with pytest.raises(kvm_vm.KVMError, match="Reinstall cancelled"):
                kvm_vm.confirm_reinstall("web01", yes=False)


@pytest.fixture
def reinstall_machine(tmp_path, monkeypatch):
    """Real reinstall/filesystem, with only host programs simulated."""
    for key in ("BASE_DIR", "VM_DIR", "STATE_DIR", "CLOUD_DIR", "DEF_DIR"):
        directory = tmp_path / key.lower()
        directory.mkdir()
        monkeypatch.setattr(kvm_vm, key, directory)
    base = kvm_vm.BASE_DIR / "base.qcow2"
    base.write_bytes(b"base image")
    disk = kvm_vm.VM_DIR / "test01.qcow2"
    disk.write_bytes(b"original guest data")
    cfg = kvm_vm.normalize_definition(_minimal_raw(
        storage={"image": {"path": str(base)}},
        network={"mode": "nat", "libvirt_network": "default",
                 "mac": "52:54:00:99:88:77", "ipv4": {"method": "dhcp"}},
    ))
    cdir = kvm_vm.CLOUD_DIR / "test01"
    cdir.mkdir()
    for filename in ("seed.img", "user-data", "meta-data", "network-config"):
        (cdir / filename).write_bytes(b"original " + filename.encode())
    definition = kvm_vm.DEF_DIR / "test01.yaml"
    seed_legacy_state(kvm_vm, cfg, disk, {}, "original-instance", definition)
    # Unmigrated VM. Legacy create, clone and reinstall stay on effective YAML.
    # Native publication is covered by the native lifecycle tests.
    monkeypatch.setattr(kvm_vm, "NATIVE_CUTOVER_ENABLED", False)
    clone_definition = tmp_path / "clone.yaml"
    clone_cfg = dict(cfg, vm=dict(cfg["vm"], name="clone01"))
    kvm_vm.yaml_dump(clone_definition, clone_cfg)
    originals = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    machine = {"defined": True, "failure": "checkpoint refusal", "disk": disk,
               "originals": originals, "root": tmp_path}
    monkeypatch.setattr(kvm_vm.shutil, "which", lambda name: None if name == "restorecon" else name)

    def external(cmd, **kwargs):
        code, stdout, stderr = 0, "", ""
        if cmd[0] == "virsh":
            action = cmd[3]
            if action == "dominfo":
                exists = machine["defined"] if cmd[4] == "test01" else machine.get("target_defined", False)
                code = 0 if exists else 1
            elif action == "domstate":
                stdout = machine.get("power", "shut off")
            elif action == "domjobinfo":
                stdout = "Job type: " + machine.get("job", "None")
            elif action == "blockjob":
                stdout = machine.get("blockjob", "")
            elif action == "list":
                stdout = "test01\nother" if machine.get("other_domain_disk") else "test01"
            elif action == "net-info":
                stdout = "Active: yes"
            elif action == "net-dumpxml":
                stdout = '<network><forward mode="nat"/></network>'
            elif action == "checkpoint-list":
                stdout = machine.get("checkpoints", "")
            elif action == "snapshot-list":
                stdout = machine.get("snapshots", "")
            elif action == "dumpxml":
                root = kvm_vm.ET.Element("domain")
                devices = kvm_vm.ET.SubElement(root, "devices")
                item = kvm_vm.ET.SubElement(devices, "disk", type=machine.get("system_type", "file"), device="disk")
                kvm_vm.ET.SubElement(item, "driver", type="qcow2")
                source_disk = machine["other_domain_disk"] if cmd[4] == "other" else machine.get("active_disk", disk)
                kvm_vm.ET.SubElement(item, "source", **{("dev" if machine.get("system_type") == "block" else "file"): str(source_disk)})
                kvm_vm.ET.SubElement(item, "target", dev="vda")
                for extra in machine.get("extra_disks", []):
                    devices.append(kvm_vm.ET.fromstring(extra))
                if machine.get("os_metadata"):
                    ns = "{http://libosinfo.org/xmlns/libvirt/domain/1.0}"
                    osinfo = kvm_vm.ET.SubElement(kvm_vm.ET.SubElement(root, "metadata"), ns + "libosinfo")
                    kvm_vm.ET.SubElement(osinfo, ns + "os", id=machine["os_metadata"])
                stdout = kvm_vm.ET.tostring(root, encoding="unicode")
            elif action == "attach-device":
                machine.setdefault("attached", []).append(Path(cmd[5]).read_text())
            elif action == "start":
                machine["power"] = "running"
            elif action == "undefine":
                if machine["failure"]:
                    code, stderr = 1, machine["failure"]
                elif machine.get("nvram") and not any(flag in cmd for flag in ("--nvram", "--keep-nvram")):
                    code, stderr = 1, "NVRAM requires explicit handling"
                else:
                    if "--nvram" in cmd and machine.get("nvram"):
                        machine["nvram"].unlink()
                    machine["defined"] = False
            elif action == "autostart":
                pass
            else:
                raise AssertionError(cmd)
        elif cmd[:2] == ["qemu-img", "info"]:
            info = {"format": "qcow2", "virtual-size": 20 * 1024**3}
            if Path(cmd[-1]) == disk:
                info.update(machine.get("disk_info", {}))
            info.update(machine.get("other_images", {}).get(str(Path(cmd[-1])), {}))
            stdout = json.dumps(info)
        elif cmd[:2] == ["qemu-img", "convert"]:
            Path(cmd[-1]).write_bytes(disk.read_bytes() if Path(cmd[-2]) == disk else b"replacement guest data")
        elif cmd[0] == "virt-sysprep":
            if "--list-operations" in cmd:
                stdout = "machine-id\nssh-hostkeys"
        elif cmd[0] == "virt-customize":
            pass
        elif cmd[0] == "osinfo-query":
            stdout = machine.get("osinfo", "")
        elif cmd[0] == "cloud-localds":
            Path(cmd[-3]).write_bytes(b"replacement seed")
        elif cmd[0] == "virt-install":
            machine["install_command"] = cmd
            if cmd[cmd.index("--name") + 1] == "test01":
                machine["defined"] = True
            else:
                machine["target_defined"] = True
            if not machine.get("install_succeeds"):
                code, stderr = 1, "domain defined but start failed"
        else:
            raise AssertionError(cmd)
        if code and kwargs.get("check"):
            raise subprocess.CalledProcessError(code, cmd, stdout, stderr)
        return subprocess.CompletedProcess(cmd, code, stdout, stderr)

    monkeypatch.setattr(kvm_vm.subprocess, "run", external)
    machine["args"] = argparse.Namespace(name="test01", force=False, dry_run=False,
        yes=True, refresh_image=False, no_start=True, source="test01", definition=str(clone_definition))
    return machine


@pytest.mark.parametrize("reason", ["checkpoint refusal", "arbitrary undefine failure"])
def test_reinstall_undefine_failure_preserves_existing_data(reinstall_machine, reason):
    machine = reinstall_machine
    machine["failure"] = reason
    with pytest.raises(kvm_vm.KVMError, match=reason):
        kvm_vm.cmd_reinstall(machine["args"])
    assert machine["defined"]
    for path, contents in machine["originals"].items():
        assert path.read_bytes() == contents
    assert len(list(machine["disk"].parent.glob(".test01-reinstall-*/domain.xml"))) == 1


def test_reinstall_preserves_unowned_staging_files(reinstall_machine):
    machine = reinstall_machine
    disk = machine["disk"]
    stale = disk.with_name(disk.name + ".reinstall.tmp")
    nested = stale.with_suffix(stale.suffix + ".tmp")
    for path in (stale, nested):
        path.write_bytes(b"previous attempt: recover manually")
    with pytest.raises(kvm_vm.KVMError, match="checkpoint refusal"):
        kvm_vm.cmd_reinstall(machine["args"])
    for path in (stale, nested):
        assert path.read_bytes() == b"previous attempt: recover manually"


def test_reinstall_late_failure_preserves_replacement(reinstall_machine, caplog, capsys):
    machine = reinstall_machine
    machine["failure"] = None
    with pytest.raises(subprocess.CalledProcessError) as error:
        kvm_vm.cmd_reinstall(machine["args"])
    assert error.value.stderr == "domain defined but start failed"
    assert machine["defined"]
    assert machine["disk"].read_bytes() == b"replacement guest data"
    assert (kvm_vm.CLOUD_DIR / "test01" / "seed.img").read_bytes() == b"replacement seed"
    for path, contents in machine["originals"].items():
        if path.parent in (kvm_vm.STATE_DIR, kvm_vm.DEF_DIR):
            assert path.read_bytes() == contents
    assert "Reinstalled VM:" not in capsys.readouterr().out
    assert "manual recovery" in caplog.text
    assert "replacement" in caplog.text


def test_reinstall_cleanup_failure_keeps_original_error(reinstall_machine, monkeypatch, caplog):
    machine = reinstall_machine

    def denied(path, *args, **kwargs):
        raise PermissionError("staging cleanup denied")

    monkeypatch.setattr(kvm_vm.shutil, "rmtree", denied)
    def conversion_failed(*args):
        raise kvm_vm.KVMError("conversion failed")
    monkeypatch.setattr(kvm_vm, "make_disk_from_base", conversion_failed)
    with pytest.raises(kvm_vm.KVMError, match="conversion failed"):
        kvm_vm.cmd_reinstall(machine["args"])
    for path, contents in machine["originals"].items():
        assert path.read_bytes() == contents
    leftovers = list(machine["disk"].parent.glob(".test01-reinstall-*"))
    assert len(leftovers) == 1
    assert str(leftovers[0]) in caplog.text
    assert "staging cleanup denied" in caplog.text


def test_reinstall_success_through_command_boundary(reinstall_machine, capsys):
    machine = reinstall_machine
    machine.update(failure=None, install_succeeds=True)
    assert kvm_vm.cmd_reinstall(machine["args"]) == 0
    assert machine["defined"]
    assert machine["disk"].read_bytes() == b"replacement guest data"
    state = json.loads((kvm_vm.STATE_DIR / "test01.json").read_text())
    assert state["disk"] == str(machine["disk"])
    assert state["instance_id"] != "original-instance"
    assert Path(state["seed"]).read_bytes() == b"replacement seed"
    assert not list(machine["disk"].parent.glob(".test01-reinstall-*"))
    assert "Reinstalled VM: test01" in capsys.readouterr().out


@pytest.mark.parametrize("interruption", ["keyboard", "terminate"])
def test_reinstall_interruption_keeps_domain_recovery_files(reinstall_machine, monkeypatch, caplog, interruption):
    machine = reinstall_machine
    machine["failure"] = None
    original = kvm_vm.undefine_domain
    old_handler = kvm_vm.signal.getsignal(kvm_vm.signal.SIGTERM)

    def interrupted(name):
        original(name)
        if interruption == "terminate":
            handler = kvm_vm.signal.getsignal(kvm_vm.signal.SIGTERM)
            assert callable(handler), "reinstall must handle SIGTERM"
            handler(kvm_vm.signal.SIGTERM, None)
        raise KeyboardInterrupt

    monkeypatch.setattr(kvm_vm, "undefine_domain", interrupted)
    with pytest.raises(KeyboardInterrupt):
        kvm_vm.cmd_reinstall(machine["args"])
    assert not machine["defined"]
    assert machine["disk"].read_bytes() == b"original guest data"
    recovery = list(machine["disk"].parent.glob(".test01-reinstall-*"))
    assert len(recovery) == 1
    xml = recovery[0] / "domain.xml"
    root = kvm_vm.ET.parse(xml).getroot()
    assert root.find("./devices/disk/source").get("file") == str(machine["disk"])
    assert (recovery[0] / "RECOVERY.txt").is_file()
    assert "manual recovery" in caplog.text
    assert str(xml) in caplog.text
    assert kvm_vm.signal.getsignal(kvm_vm.signal.SIGTERM) == old_handler


def test_reinstall_interrupt_after_replacement_warns_against_starting_old_xml(reinstall_machine, monkeypatch, caplog):
    machine = reinstall_machine
    machine["failure"] = None

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(kvm_vm, "define_vm", interrupted)
    with pytest.raises(KeyboardInterrupt):
        kvm_vm.cmd_reinstall(machine["args"])
    assert machine["disk"].read_bytes() == b"replacement guest data"
    recovery = next(machine["disk"].parent.glob(".test01-reinstall-*"))
    assert "Disk replacement may have started" in (recovery / "RECOVERY.txt").read_text()
    assert (recovery / "domain.xml").is_file()
    assert "original disk has not been restored" in caplog.text


@pytest.mark.parametrize("operation", ["reinstall", "clone", "delete"])
def test_lifecycle_refuses_backup_checkpoints_before_mutation(reinstall_machine, operation):
    machine = reinstall_machine
    machine["checkpoints"] = "backup-baseline"
    with pytest.raises(kvm_vm.KVMError, match="Backup checkpoints"):
        args = machine["args"]
        args.source = args.name
        args.keep_storage = True
        getattr(kvm_vm, "cmd_" + operation)(args)
    assert machine["defined"]
    for path, contents in machine["originals"].items():
        assert path.read_bytes() == contents


@pytest.mark.parametrize("operation", ["reinstall", "clone", "delete"])
def test_lifecycle_refuses_stale_disk_path(reinstall_machine, operation):
    machine = reinstall_machine
    active = machine["disk"].with_name("overlay.qcow2")
    active.write_bytes(b"current guest writes")
    machine["active_disk"] = active
    machine["args"].source = "test01"
    machine["args"].keep_storage = True
    with pytest.raises(kvm_vm.KVMError, match="disk path"):
        getattr(kvm_vm, "cmd_" + operation)(machine["args"])
    assert active.read_bytes() == b"current guest writes"
    for path, contents in machine["originals"].items():
        assert path.read_bytes() == contents


@pytest.mark.parametrize("info", [
    {"backing-filename": "base.qcow2"},
    {"snapshots": [{"name": "manual"}]},
    {"format-specific": {"data": {"bitmaps": [{"name": "backup"}]}}},
])
def test_reinstall_refuses_image_recovery_dependencies(reinstall_machine, info):
    machine = reinstall_machine
    machine["disk_info"] = info
    with pytest.raises(kvm_vm.KVMError, match="recovery data"):
        kvm_vm.cmd_reinstall(machine["args"])
    for path, contents in machine["originals"].items():
        assert path.read_bytes() == contents


@pytest.mark.parametrize("conflict", ["snapshots", "job", "blockjob"])
def test_reinstall_refuses_recovery_conflicts(reinstall_machine, conflict):
    machine = reinstall_machine
    machine[conflict] = "active-work"
    machine["power"] = "running"
    machine["args"].force = True
    with pytest.raises(kvm_vm.KVMError, match="recovery operation"):
        kvm_vm.cmd_reinstall(machine["args"])
    for path, contents in machine["originals"].items():
        assert path.read_bytes() == contents


def test_conflicting_lifecycle_work_preserves_lock_and_vm(reinstall_machine):
    machine = reinstall_machine
    lock = kvm_vm.STATE_DIR / ".lifecycle-lock"
    lock.mkdir()
    owner = lock / "owner"
    owner.write_text("another operator")
    with pytest.raises(kvm_vm.KVMError, match="lifecycle operation"):
        kvm_vm.cmd_reinstall(machine["args"])
    assert owner.read_text() == "another operator"
    for path, contents in machine["originals"].items():
        assert path.read_bytes() == contents


@pytest.mark.parametrize("filename", ["dependent.qcow2", "dependent.img", "dependent"])
@pytest.mark.parametrize("operation", ["delete", "reinstall"])
@pytest.mark.parametrize("backing_format", ["absolute", "relative", "full"])
def test_lifecycle_preserves_disk_used_by_unattached_overlay(reinstall_machine, filename, operation, backing_format):
    machine = reinstall_machine
    overlay = machine["disk"].with_name(filename)
    overlay.write_bytes(b"dependent writes")
    info = {"backing-filename": machine["disk"].name if backing_format == "relative" else str(machine["disk"])}
    if backing_format == "full":
        info = {"full-backing-filename": str(machine["disk"]), "backing-filename": "stale-relative-name"}
    machine["other_images"] = {str(overlay): info}
    machine["args"].keep_storage = False
    with pytest.raises(kvm_vm.KVMError, match="dependent disk"):
        getattr(kvm_vm, "cmd_" + operation)(machine["args"])
    assert machine["defined"]
    assert overlay.read_bytes() == b"dependent writes"
    for path, contents in machine["originals"].items():
        assert path.read_bytes() == contents


def test_keep_storage_preserves_nvram_and_managed_files(reinstall_machine):
    machine = reinstall_machine
    nvram = machine["root"] / "firmware.vars"
    nvram.write_bytes(b"firmware state")
    machine.update(failure=None, nvram=nvram)
    machine["args"].keep_storage = True
    assert kvm_vm.cmd_delete(machine["args"]) == 0
    assert not machine["defined"]
    assert nvram.read_bytes() == b"firmware state"
    for path, contents in machine["originals"].items():
        assert path.read_bytes() == contents


@pytest.mark.parametrize("operation", ["clone", "reinstall", "delete", "keep-storage"])
@pytest.mark.parametrize("data_kind", ["qcow2", "raw", "block"])
def test_lifecycle_allows_additional_data_disks(reinstall_machine, operation, data_kind):
    machine = reinstall_machine
    data = machine["root"] / "data.img"
    data.write_bytes(b"user data must survive")
    disk_type, attribute = ("block", "dev") if data_kind == "block" else ("file", "file")
    item = kvm_vm.ET.Element("disk", type=disk_type, device="disk")
    kvm_vm.ET.SubElement(item, "driver", name="qemu", type="raw" if data_kind == "block" else data_kind)
    kvm_vm.ET.SubElement(item, "source", **{attribute: str(data)})
    kvm_vm.ET.SubElement(item, "target", dev="vdb", bus="virtio")
    extra_xml = kvm_vm.ET.tostring(item, encoding="unicode")
    machine.update(failure=None, install_succeeds=True, extra_disks=[extra_xml],
                   other_images={str(data): {"format": "raw" if data_kind == "block" else data_kind}})
    machine["args"].keep_storage = operation == "keep-storage"
    command = "delete" if operation == "keep-storage" else operation
    assert getattr(kvm_vm, "cmd_" + command)(machine["args"]) == 0
    assert data.read_bytes() == b"user data must survive"
    if operation == "reinstall":
        assert machine["attached"] == [extra_xml]
        assert "--noreboot" in machine["install_command"]
    if operation == "clone":
        assert not machine.get("attached")
    if operation == "keep-storage":
        for path, contents in machine["originals"].items():
            assert path.read_bytes() == contents


@pytest.mark.parametrize("operation", ["clone", "reinstall", "delete", "keep-storage"])
def test_lifecycle_allows_raw_system_file(reinstall_machine, operation):
    machine = reinstall_machine
    machine.update(failure=None, install_succeeds=True, disk_info={"format": "raw"})
    machine["args"].keep_storage = operation == "keep-storage"
    command = "delete" if operation == "keep-storage" else operation
    assert getattr(kvm_vm, "cmd_" + command)(machine["args"]) == 0


def test_keep_storage_allows_block_system_disk(reinstall_machine):
    machine = reinstall_machine
    machine.update(failure=None, system_type="block", disk_info={"format": "raw"})
    machine["args"].keep_storage = True
    assert kvm_vm.cmd_delete(machine["args"]) == 0
    assert not machine["defined"]
    for path, contents in machine["originals"].items():
        assert path.read_bytes() == contents


@pytest.mark.parametrize("attach_fails", [False, True])
def test_reinstall_starts_only_after_data_disks_are_attached(reinstall_machine, monkeypatch, attach_fails):
    machine = reinstall_machine
    data = machine["root"] / "data.img"
    data.write_bytes(b"user data")
    machine.update(failure=None, install_succeeds=True,
                   extra_disks=[f'<disk type="file" device="disk"><source file="{data}"/><target dev="vdb"/></disk>'])
    machine["args"].no_start = False
    original = kvm_vm.subprocess.run
    actions = []

    def external(cmd, **kwargs):
        if cmd[0] == "virsh":
            actions.append(cmd[3])
            if cmd[3] == "attach-device" and attach_fails:
                raise subprocess.CalledProcessError(1, cmd, stderr="attachment failed")
        return original(cmd, **kwargs)

    monkeypatch.setattr(kvm_vm.subprocess, "run", external)
    if attach_fails:
        with pytest.raises(subprocess.CalledProcessError):
            kvm_vm.cmd_reinstall(machine["args"])
        assert "start" not in actions
        assert list(machine["disk"].parent.glob(".test01-reinstall-*/domain.xml"))
    else:
        assert kvm_vm.cmd_reinstall(machine["args"]) == 0
        assert actions.index("attach-device") < actions.index("start")
    assert "--noreboot" in machine["install_command"]
    assert data.read_bytes() == b"user data"


@pytest.mark.parametrize("operation", ["clone", "reinstall", "delete", "keep-storage"])
@pytest.mark.parametrize("conflict", ["backing", "bitmap", "job", "mismatch"])
def test_data_disk_recovery_conflicts_still_refuse_before_mutation(reinstall_machine, monkeypatch, operation, conflict):
    machine = reinstall_machine
    data = machine["root"] / "data.qcow2"
    data.write_bytes(b"data disk")
    item = kvm_vm.ET.Element("disk", type="file", device="disk")
    kvm_vm.ET.SubElement(item, "source", file=str(data))
    kvm_vm.ET.SubElement(item, "target", dev="vdb")
    machine.update(failure=None, install_succeeds=True, power="running",
                   extra_disks=[kvm_vm.ET.tostring(item, encoding="unicode")])
    # clone requires shutoff; test active jobs through the mutating commands.
    if operation == "clone":
        machine["power"] = "shut off"
        if conflict == "job":
            machine["power"] = "running"
    if conflict == "backing":
        machine["other_images"] = {str(data): {"backing-filename": "baseline.qcow2"}}
    if conflict == "bitmap":
        machine["other_images"] = {str(data): {"format-specific": {"data": {"bitmaps": [{"name": "backup"}]}}}}
    original = kvm_vm.subprocess.run

    def external(cmd, **kwargs):
        result = original(cmd, **kwargs)
        if conflict == "job" and cmd[0] == "virsh" and cmd[3] == "blockjob" and cmd[5] == "vdb":
            result.stdout = "active commit"
        if conflict == "mismatch" and cmd[0] == "virsh" and cmd[3] == "dumpxml" and "--inactive" in cmd:
            root = kvm_vm.ET.fromstring(result.stdout)
            root.findall("./devices/disk/source")[-1].set("file", str(data.with_suffix(".other")))
            result.stdout = kvm_vm.ET.tostring(root, encoding="unicode")
        return result

    monkeypatch.setattr(kvm_vm.subprocess, "run", external)
    machine["args"].keep_storage = operation == "keep-storage"
    machine["args"].force = True
    command = "delete" if operation == "keep-storage" else operation
    with pytest.raises(kvm_vm.KVMError):
        getattr(kvm_vm, "cmd_" + command)(machine["args"])
    assert machine["defined"]
    assert data.read_bytes() == b"data disk"
    for path, contents in machine["originals"].items():
        assert path.read_bytes() == contents


def test_clone_failure_keeps_disk_when_target_undefine_would_fail(reinstall_machine):
    machine = reinstall_machine
    with pytest.raises(subprocess.CalledProcessError):
        kvm_vm.cmd_clone(machine["args"])
    target = kvm_vm.VM_DIR / "clone01.qcow2"
    assert machine["target_defined"]
    assert target.read_bytes() == b"original guest data"
    assert (kvm_vm.CLOUD_DIR / "clone01" / "seed.img").is_file()
    for path, contents in machine["originals"].items():
        assert path.read_bytes() == contents


def test_clone_refuses_unowned_cloud_artifacts(reinstall_machine):
    machine = reinstall_machine
    cloud = kvm_vm.CLOUD_DIR / "clone01"
    cloud.mkdir()
    seed = cloud / "seed.img"
    seed.write_bytes(b"untracked recovery seed")
    with pytest.raises(kvm_vm.KVMError, match="Existing artifacts"):
        kvm_vm.cmd_clone(machine["args"])
    assert seed.read_bytes() == b"untracked recovery seed"
    assert not (kvm_vm.VM_DIR / "clone01.qcow2").exists()


@pytest.mark.parametrize("operation", ["create", "clone"])
def test_creation_seed_failure_cleans_owned_files_and_allows_retry(reinstall_machine, monkeypatch, operation):
    machine = reinstall_machine
    original = kvm_vm.subprocess.run

    def failed(cmd, **kwargs):
        if cmd[0] == "cloud-localds":
            # libvirt changes seed ownership, but QEMU must also traverse its parent.
            assert (kvm_vm.CLOUD_DIR / "clone01").stat().st_mode & 0o111 == 0o111
            raise subprocess.CalledProcessError(1, cmd, stderr="seed failed")
        return original(cmd, **kwargs)

    monkeypatch.setattr(kvm_vm.subprocess, "run", failed)
    with pytest.raises(subprocess.CalledProcessError):
        getattr(kvm_vm, "cmd_" + operation)(machine["args"])
    assert not (kvm_vm.VM_DIR / "clone01.qcow2").exists()
    assert not (kvm_vm.CLOUD_DIR / "clone01").exists()
    for path, content in machine["originals"].items():
        assert path.read_bytes() == content
    monkeypatch.setattr(kvm_vm.subprocess, "run", original)
    machine["install_succeeds"] = True
    assert getattr(kvm_vm, "cmd_" + operation)(machine["args"]) == 0


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission semantics")
@pytest.mark.parametrize("operation", ["create", "clone", "reinstall"])
def test_cloud_directory_traversable_with_private_umask(reinstall_machine, operation):
    machine = reinstall_machine
    machine.update(failure=None, install_succeeds=True)
    previous = os.umask(0o077)
    try:
        assert getattr(kvm_vm, "cmd_" + operation)(machine["args"]) == 0
    finally:
        os.umask(previous)
    name = "test01" if operation == "reinstall" else "clone01"
    cloud = kvm_vm.CLOUD_DIR / name
    assert cloud.stat().st_mode & 0o777 == 0o755
    assert (cloud / "user-data").stat().st_mode & 0o077 == 0


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission semantics")
def test_storage_directories_override_umask_only_for_new_directories(tmp_path, monkeypatch):
    existing = tmp_path / "existing"
    existing.mkdir(mode=0o700)
    for key in ("BASE_DIR", "VM_DIR", "CLOUD_DIR", "STATE_DIR", "DEF_DIR"):
        monkeypatch.setattr(kvm_vm, key, existing / key / "nested")
    previous = os.umask(0o077)
    try:
        kvm_vm.ensure_dirs()
    finally:
        os.umask(previous)
    for directory in (kvm_vm.BASE_DIR, kvm_vm.VM_DIR, kvm_vm.CLOUD_DIR):
        assert directory.stat().st_mode & 0o777 == 0o755
        assert directory.parent.stat().st_mode & 0o777 == 0o755
    assert existing.stat().st_mode & 0o777 == 0o700
    assert kvm_vm.STATE_DIR.stat().st_mode & 0o777 == 0o700


def test_clone_can_replace_stale_target_state(reinstall_machine):
    machine = reinstall_machine
    cfg = kvm_vm.yaml_load(Path(machine["args"].definition))
    seed_legacy_state(kvm_vm, cfg, kvm_vm.VM_DIR / "clone01.qcow2", {}, "stale", Path(machine["args"].definition))
    machine["install_succeeds"] = True
    assert kvm_vm.cmd_clone(machine["args"]) == 0
    assert kvm_vm.load_state("clone01")["instance_id"] != "stale"


@pytest.mark.parametrize("operation", ["clone", "reinstall"])
@pytest.mark.parametrize("requested, expected", [(None, "q35"), ("pc", "pc"), ("pc-q35-9.2", "pc-q35-9.2")])
def test_machine_lifecycle(reinstall_machine, operation, requested, expected):
    machine = reinstall_machine
    name = "clone01" if operation == "clone" else "test01"
    definition = (Path(machine["args"].definition) if operation == "clone"
                  else kvm_vm.DEF_DIR / "test01.yaml")
    raw = kvm_vm.yaml_load(definition)
    if requested is None:
        raw["vm"].pop("machine", None)
    else:
        raw["vm"]["machine"] = requested
    kvm_vm.yaml_dump(definition, raw)
    machine.update(failure=None, install_succeeds=True)
    assert getattr(kvm_vm, "cmd_" + operation)(machine["args"]) == 0
    install = machine["install_command"]
    assert install[install.index("--machine") + 1] == expected
    assert kvm_vm.yaml_load(kvm_vm.DEF_DIR / f"{name}.yaml")["vm"]["machine"] == expected


def osinfo_rows(*short_ids):
    rows = [f" {short:<12} | Some OS | 1 | http://example.org/{short}" for short in short_ids]
    return "\n".join([" Short ID | Name | Version | ID", "----+----+----+----"] + rows)


def clone_with(machine, *, source=None, target=None):
    """Clone test01 to clone01 after changing the source's effective and target definitions."""
    for path, changes in ((kvm_vm.DEF_DIR / "test01.yaml", source), (Path(machine["args"].definition), target)):
        raw = kvm_vm.yaml_load(path)
        for section, values in (changes or {}).items():
            raw[section].update(values)
        kvm_vm.yaml_dump(path, raw)
    machine["install_succeeds"] = True
    assert kvm_vm.cmd_clone(machine["args"]) == 0
    install = machine["install_command"]
    saved = kvm_vm.yaml_load(kvm_vm.DEF_DIR / "clone01.yaml")["vm"]["os_variant"]
    return install[install.index("--os-variant") + 1], saved


@pytest.mark.parametrize("source, expected", [
    ({"vm": {"os_variant": "debian12"}}, "debian12"),
    ({"storage": {"image": {"distro": "rocky10", "path": None}}}, "rocky10"),
])
def test_clone_inherits_the_source_os_variant(reinstall_machine, caplog, source, expected):
    caplog.set_level(logging.INFO)
    reinstall_machine["osinfo"] = osinfo_rows("debian12", "rocky10", "rocky9")
    assert clone_with(reinstall_machine, source=source) == (expected, expected)
    assert f"OS variant {expected} inherited from source VM test01" in caplog.text


def test_clone_dry_run_shows_the_inherited_variant(reinstall_machine, capsys):
    source_def = kvm_vm.DEF_DIR / "test01.yaml"
    raw = kvm_vm.yaml_load(source_def)
    raw["vm"]["os_variant"] = "debian12"
    kvm_vm.yaml_dump(source_def, raw)
    reinstall_machine["args"].dry_run = True
    assert kvm_vm.cmd_clone(reinstall_machine["args"]) == 0
    preview = kvm_vm.yaml.safe_load(capsys.readouterr().out.split("passed\n", 1)[1])
    assert preview["vm"]["os_variant"] == "debian12"
    assert "install_command" not in reinstall_machine


def test_inherited_alias_falls_back_like_create(reinstall_machine):
    reinstall_machine["osinfo"] = osinfo_rows("rocky9")
    source = {"storage": {"image": {"distro": "rocky10", "path": None}}}
    assert clone_with(reinstall_machine, source=source) == ("rocky9", "rocky10")


@pytest.mark.parametrize("explicit", ["target yaml", "KVM_VM_OS"])
def test_clone_target_variant_wins_over_the_source(reinstall_machine, monkeypatch, explicit):
    reinstall_machine["osinfo"] = osinfo_rows("debian12", "rocky10")
    source = {"storage": {"image": {"distro": "rocky10", "path": None}}}
    target = {"vm": {"os_variant": "debian12"}} if explicit == "target yaml" else None
    if explicit == "KVM_VM_OS":
        monkeypatch.setenv("KVM_VM_OS", "debian12")
    assert clone_with(reinstall_machine, source=source, target=target) == ("debian12", "debian12")


@pytest.mark.parametrize("known, expected", [(("rocky9",), ("rocky9", "rocky9")), ((), ("generic", None))])
def test_clone_without_a_source_record_uses_the_domain_metadata(reinstall_machine, known, expected):
    reinstall_machine.update(osinfo=osinfo_rows(*known), os_metadata="http://example.org/rocky9")
    assert clone_with(reinstall_machine) == expected


def test_clone_without_any_record_uses_generic(reinstall_machine, caplog):
    caplog.set_level(logging.INFO)
    assert clone_with(reinstall_machine) == ("generic", None)
    assert "inherited from source" not in caplog.text


@pytest.mark.parametrize("unsafe", ["inventory", "referenced", "replaced", "cleanup"])
def test_creation_cleanup_refuses_uncertain_resources(reinstall_machine, monkeypatch, caplog, unsafe):
    machine = reinstall_machine
    target = kvm_vm.VM_DIR / "clone01.qcow2"
    cloud = kvm_vm.CLOUD_DIR / "clone01"
    original = kvm_vm.subprocess.run
    failed = False

    def external(cmd, **kwargs):
        nonlocal failed
        if cmd[0] == "cloud-localds":
            failed = True
            if unsafe == "referenced":
                machine["other_domain_disk"] = target
            if unsafe == "replaced":
                cloud.rename(cloud.with_name("previous-cloud"))
                cloud.mkdir()
                (cloud / "foreign").write_bytes(b"do not remove")
            raise subprocess.CalledProcessError(7, cmd, stderr="original seed failure")
        if failed and unsafe == "inventory" and cmd[0] == "virsh" and cmd[3] == "list":
            raise subprocess.CalledProcessError(1, cmd, stderr="inventory unavailable")
        return original(cmd, **kwargs)

    original_unlink = Path.unlink
    def unlink(path, *args, **kwargs):
        if unsafe == "cleanup" and path == target:
            raise PermissionError("cleanup denied")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(kvm_vm.subprocess, "run", external)
    monkeypatch.setattr(Path, "unlink", unlink)
    with pytest.raises(subprocess.CalledProcessError) as error:
        kvm_vm.cmd_clone(machine["args"])
    assert error.value.returncode == 7
    assert target.exists() and cloud.exists()
    assert "manual recovery" in caplog.text
    if unsafe == "replaced":
        assert (cloud / "foreign").read_bytes() == b"do not remove"


def test_reinstall_uses_inspected_disk_when_manifest_is_absent(reinstall_machine):
    machine = reinstall_machine
    actual = machine["disk"].with_name("actual.qcow2")
    machine["disk"].rename(actual)
    machine.update(active_disk=actual, failure=None, install_succeeds=True)
    (kvm_vm.STATE_DIR / "test01.json").unlink()
    assert kvm_vm.cmd_reinstall(machine["args"]) == 0
    assert actual.read_bytes() == b"replacement guest data"
    restored = json.loads((kvm_vm.STATE_DIR / "test01.json").read_text())
    assert Path(restored["disk"]) == actual.resolve()
    assert not machine["disk"].exists()


def test_delete_checks_references_to_manifest_cloud_directory(reinstall_machine):
    machine = reinstall_machine
    cloud = kvm_vm.CLOUD_DIR / "test01"
    shared = cloud / "shared.qcow2"
    shared.write_bytes(b"other guest data")
    machine["other_domain_disk"] = shared
    machine["args"].keep_storage = False
    with pytest.raises(kvm_vm.KVMError, match="referenced by domain"):
        kvm_vm.cmd_delete(machine["args"])
    assert shared.read_bytes() == b"other guest data"
    assert machine["defined"]


def test_delete_refuses_state_paths_outside_managed_directories(reinstall_machine):
    machine = reinstall_machine
    machine.update(failure=None)
    other = kvm_vm.DEF_DIR / "other.yaml"
    other.write_bytes(b"other definition")
    base = kvm_vm.BASE_DIR / "base.qcow2"
    manifest = kvm_vm.STATE_DIR / "test01.json"
    state = json.loads(manifest.read_text())
    state["seed"] = str(kvm_vm.CLOUD_DIR / "test01" / ".." / ".." / "base_dir" / "base.qcow2")
    state["cloud_dir"] = str(kvm_vm.CLOUD_DIR / "test01" / ".." / ".." / "base_dir")
    state["definition"] = str(other)
    manifest.write_text(json.dumps(state))
    machine["args"].keep_storage = False
    with pytest.raises(kvm_vm.KVMError, match="managed path"):
        kvm_vm.cmd_delete(machine["args"])
    assert machine["defined"]
    assert other.read_bytes() == b"other definition"
    assert base.read_bytes() == b"base image"
    assert machine["disk"].read_bytes() == b"original guest data"


def test_delete_refuses_a_symlinked_system_disk(reinstall_machine):
    machine = reinstall_machine
    machine.update(failure=None)
    disk = machine["disk"]
    disk.unlink()
    disk.symlink_to(kvm_vm.BASE_DIR / "base.qcow2")
    machine["args"].keep_storage = False
    with pytest.raises(kvm_vm.KVMError, match="symlink"):
        kvm_vm.cmd_delete(machine["args"])
    assert (kvm_vm.BASE_DIR / "base.qcow2").read_bytes() == b"base image"
    assert disk.is_symlink()
    assert machine["defined"]


@pytest.fixture
def stale_create(tmp_path, monkeypatch):
    for attr in ("VM_DIR", "CLOUD_DIR", "DEF_DIR", "BASE_DIR"):
        path = tmp_path / attr
        path.mkdir()
        monkeypatch.setattr(kvm_vm, attr, path)
    kvm_vm.STATE_DIR.mkdir()
    definition = tmp_path / "vm.yaml"
    kvm_vm.yaml_dump(definition, _minimal_raw())
    disk = kvm_vm.VM_DIR / "test01.qcow2"
    # These cases cover legacy stale-state replacement. Native create refuses it.
    seed_legacy_state(kvm_vm, kvm_vm.normalize_definition(_minimal_raw()), disk, {}, "old", definition)
    monkeypatch.setattr(kvm_vm, "NATIVE_CUTOVER_ENABLED", False)
    manifest = kvm_vm.STATE_DIR / "test01.json"
    for func in ("require_commands", "require_cloud_seed_generator", "validate_network_attachment",
                 "resolve_ssh_keys", "restore_selinux", "define_vm"):
        monkeypatch.setattr(kvm_vm, func, MagicMock())
    monkeypatch.setattr(kvm_vm, "domain_exists", lambda name: False)
    monkeypatch.setattr(kvm_vm, "run", MagicMock(return_value=subprocess.CompletedProcess([], 0, "", "")))
    monkeypatch.setattr(kvm_vm, "existing_macs", lambda: set())
    monkeypatch.setattr(kvm_vm, "acquire_base_image", lambda *args: tmp_path / "base")
    monkeypatch.setattr(kvm_vm, "make_disk_from_base", lambda base, target, size: target.write_bytes(b"new disk"))
    monkeypatch.setattr(kvm_vm, "make_cloud_files", lambda *args, **kwargs: (None, None, None, "new"))
    return kvm_vm.build_parser().parse_args(["create", str(definition), "--no-start", "--yes"]), manifest, disk


def test_native_create_refuses_stale_state(stale_create, monkeypatch, tmp_path):
    args, manifest, disk = stale_create
    original = manifest.read_bytes()
    provisioning = tmp_path / "provisioning"
    provisioning.mkdir(mode=0o700)
    monkeypatch.setattr(kvm_vm, "PROVISIONING_DIR", provisioning)
    monkeypatch.setattr(kvm_vm, "NATIVE_CUTOVER_ENABLED", True)
    with pytest.raises(kvm_vm.KVMError, match="Existing managed state"):
        kvm_vm.cmd_create(args)
    assert manifest.read_bytes() == original
    assert not disk.exists()
    assert not list(provisioning.iterdir())


def test_legacy_reinstall_keeps_v1_when_cutover_is_enabled(reinstall_machine, monkeypatch):
    machine = reinstall_machine
    machine.update(failure=None, install_succeeds=True)
    provisioning = machine["root"] / "provisioning"
    provisioning.mkdir(mode=0o700)
    monkeypatch.setattr(kvm_vm, "PROVISIONING_DIR", provisioning)
    monkeypatch.setattr(kvm_vm, "NATIVE_CUTOVER_ENABLED", True)
    assert kvm_vm.cmd_reinstall(machine["args"]) == 0
    state = json.loads((kvm_vm.STATE_DIR / "test01.json").read_text())
    assert state["version"] == 1
    assert (kvm_vm.DEF_DIR / "test01.yaml").is_file()
    assert not (provisioning / "test01.yaml").exists()


def test_create_replaces_state_when_domain_and_artifacts_are_absent(stale_create):
    args, manifest, disk = stale_create
    assert kvm_vm.cmd_create(args) == 0
    assert disk.read_bytes() == b"new disk"
    assert json.loads(manifest.read_text())["instance_id"] == "new"


@pytest.mark.parametrize("field", ["disk", "cloud_dir", "seed", "disk_tmp", "target_disk", "target_cloud"])
def test_create_preserves_surviving_artifacts(stale_create, field, tmp_path):
    args, manifest, disk = stale_create
    state = json.loads(manifest.read_text())
    if field == "target_disk":
        artifact = disk
    elif field == "target_cloud":
        artifact = kvm_vm.CLOUD_DIR / "test01"
    else:
        key = "disk" if field == "disk_tmp" else field
        artifact = tmp_path / (field + "-relocated")
        state[key] = str(artifact)
        if field == "disk_tmp":
            artifact = artifact.with_suffix(".tmp")
    artifact.write_bytes(b"preserved data")
    manifest.write_text(json.dumps(state))
    original = manifest.read_bytes()
    with pytest.raises(kvm_vm.KVMError, match="Existing artifacts"):
        kvm_vm.cmd_create(args)
    assert artifact.read_bytes() == b"preserved data"
    assert manifest.read_bytes() == original
    kvm_vm.define_vm.assert_not_called()


@pytest.mark.parametrize("failure", ["dry_run", "image", "libvirt", "domain"])
def test_create_retains_stale_state_until_success(stale_create, monkeypatch, failure):
    args, manifest, disk = stale_create
    original = manifest.read_bytes()
    if failure == "dry_run":
        args.dry_run = True
        assert kvm_vm.cmd_create(args) == 0
    else:
        if failure == "domain":
            kvm_vm.run.return_value.stdout = "test01\n"
            error = kvm_vm.KVMError
        else:
            error = subprocess.CalledProcessError
            target = "run" if failure == "libvirt" else "acquire_base_image"
            monkeypatch.setattr(kvm_vm, target, MagicMock(side_effect=error(1, failure)))
        with pytest.raises(error):
            kvm_vm.cmd_create(args)
    assert manifest.read_bytes() == original
    assert not disk.exists()
    kvm_vm.define_vm.assert_not_called()


class TestCmdReinstall:
    def test_domain_not_found_raises(self):
        args = MagicMock()
        args.name = "missing01"
        with patch("kvm_vm.require_commands"), \
             patch("kvm_vm.require_cloud_seed_generator"), \
             patch("kvm_vm.ensure_dirs"), \
             patch("kvm_vm.domain_exists", return_value=False):
            with pytest.raises(kvm_vm.KVMError, match="Domain does not exist: missing01"):
                kvm_vm.cmd_reinstall(args)

    def test_domain_not_managed_raises(self):
        args = MagicMock()
        args.name = "unmanaged01"
        with patch("kvm_vm.require_commands"), \
             patch("kvm_vm.require_cloud_seed_generator"), \
             patch("kvm_vm.ensure_dirs"), \
             patch("kvm_vm.domain_exists", return_value=True), \
             patch("kvm_vm.load_state", return_value=None), \
             patch("pathlib.Path.exists", return_value=False):
            with pytest.raises(kvm_vm.KVMError, match="is not managed by kvm-vm"):
                kvm_vm.cmd_reinstall(args)

    def test_running_without_force_raises(self, tmp_path):
        def_file = tmp_path / "web01.yaml"
        def_file.write_text("dummy", encoding="utf-8")
        args = MagicMock()
        args.name = "web01"
        args.force = False
        with patch("kvm_vm.require_commands"), \
             patch("kvm_vm.require_cloud_seed_generator"), \
             patch("kvm_vm.ensure_dirs"), \
             patch("kvm_vm.domain_exists", return_value=True), \
             patch("kvm_vm.load_state", return_value={"definition": str(def_file)}), \
             patch("kvm_vm.domain_state", return_value="running"):
            with pytest.raises(kvm_vm.KVMError, match="VM is running .* Shut it down first, or use --force"):
                kvm_vm.cmd_reinstall(args)

    def test_no_base_image_raises(self, tmp_path):
        raw = {
            "version": 1,
            "vm": {"name": "cloned01"},
            "storage": {"disk_gib": 20},
            "network": {"mac": "52:54:00:11:22:33", "ipv4": {"method": "dhcp"}},
            "cloud_init": {"ssh_authorized_keys": ["ssh-ed25519 AAAA... test"]},
        }
        def_file = tmp_path / "cloned01.yaml"
        kvm_vm.yaml_dump(def_file, raw)

        args = MagicMock()
        args.name = "cloned01"
        args.force = False
        args.os = None
        args.image_url = None
        args.image_path = None
        args.os_variant = None

        with patch("kvm_vm.require_commands"), \
             patch("kvm_vm.require_cloud_seed_generator"), \
             patch("kvm_vm.ensure_dirs"), \
             patch("kvm_vm.domain_exists", return_value=True), \
             patch("kvm_vm.load_state", return_value={"definition": str(def_file)}), \
             patch("kvm_vm.domain_state", return_value="shut off"):
            with pytest.raises(kvm_vm.KVMError, match="has no base image configured. Please specify --os"):
                kvm_vm.cmd_reinstall(args)

    @pytest.mark.parametrize("distro", ["debian13", "almalinux10-v2"])
    def test_dry_run_updates_os_and_keeps_other_configs(self, tmp_path, capsys, distro, monkeypatch):
        monkeypatch.setattr(kvm_vm, "local_cpu_flags", lambda: kvm_vm.X86_V2)
        raw = {
            "version": 1,
            "vm": {
                "name": "web01",
                "vcpus": 4,
                "memory_mib": 4096,
                "cpu": "host-passthrough",
                "autostart": True,
                "start": True,
                "os_variant": "ubuntu24.04",
            },
            "storage": {
                "disk_gib": 35,
                "bus": "virtio",
                "cache": "none",
                "discard": "unmap",
                "image": {"distro": "ubuntu24.04"},
            },
            "network": {
                "mode": "bridge",
                "bridge": "br0",
                "model": "virtio",
                "mac": "52:54:00:aa:bb:cc",
                "ipv4": {
                    "method": "static",
                    "address": "192.0.2.100/24",
                    "gateway": "192.0.2.1",
                    "dns": ["192.0.2.53"],
                },
                "ipv6": {"method": "disabled"},
            },
            "cloud_init": {
                "user": "sysadmin",
                "ssh_authorized_keys": ["ssh-ed25519 AAAA... sysadmin@kvm"],
                "package_update": True,
                "qemu_guest_agent": True,
                "packages": ["nginx", "curl"],
                "timezone": "Asia/Taipei",
                "runcmd": [["echo", "hello"]],
            },
        }
        def_file = tmp_path / "web01.yaml"
        kvm_vm.yaml_dump(def_file, raw)

        args = MagicMock()
        args.name = "web01"
        args.os = distro
        args.image_url = None
        args.image_path = None
        args.os_variant = None
        args.dry_run = True
        args.force = False

        with patch("kvm_vm.require_commands"), \
             patch("kvm_vm.require_cloud_seed_generator"), \
             patch("kvm_vm.ensure_dirs"), \
             patch("kvm_vm.domain_exists", return_value=True), \
             patch("kvm_vm.load_state", return_value={"definition": str(def_file), "definition_source": str(def_file)}), \
             patch("kvm_vm.domain_state", return_value="shut off"), \
             patch("kvm_vm.check_local_ip_conflicts", return_value=[]), \
             patch("kvm_vm.validate_network_attachment"):
            ret = kvm_vm.cmd_reinstall(args)
            assert ret == 0

        captured = capsys.readouterr().out
        assert "dry-run: all pre-flight checks passed" in captured
        # Parse the output YAML after the header line
        yaml_text = "\n".join(captured.splitlines()[1:])
        cfg = kvm_vm.yaml.safe_load(yaml_text)

        assert cfg["storage"]["image"]["distro"] == distro
        assert cfg["vm"]["os_variant"] == distro

        # All other configs unchanged!
        assert cfg["vm"]["name"] == "web01"
        assert cfg["vm"]["vcpus"] == 4
        assert cfg["vm"]["memory_mib"] == 4096
        assert cfg["storage"]["disk_gib"] == 35
        assert cfg["network"]["mac"] == "52:54:00:aa:bb:cc"
        assert cfg["network"]["mode"] == "bridge"
        assert cfg["network"]["bridge"] == "br0"
        assert cfg["network"]["ipv4"]["method"] == "static"
        assert cfg["network"]["ipv4"]["address"] == "192.0.2.100/24"
        assert cfg["cloud_init"]["user"] == "sysadmin"
        assert cfg["cloud_init"]["packages"] == ["nginx", "curl"]
        assert cfg["cloud_init"]["timezone"] == "Asia/Taipei"

    def test_reinstall_execution_flow(self, tmp_path, monkeypatch):
        monkeypatch.setattr(kvm_vm, "local_cpu_flags", lambda: kvm_vm.X86_V2)
        raw = _minimal_raw(network={"mac": "52:54:00:99:88:77", "ipv4": {"method": "dhcp"}})
        def_file = tmp_path / "test01.yaml"
        kvm_vm.yaml_dump(def_file, raw)

        disk = tmp_path / "test01.qcow2"
        disk.touch()

        args = MagicMock()
        args.name = "test01"
        args.os = "rocky9"
        args.image_url = None
        args.image_path = None
        args.os_variant = None
        args.dry_run = False
        args.yes = True
        args.force = True
        args.refresh_image = False
        args.no_start = False

        mock_base = tmp_path / "base.qcow2"
        mock_base.touch()

        with patch("kvm_vm.require_commands"), \
             patch("kvm_vm.require_cloud_seed_generator"), \
             patch("kvm_vm.ensure_dirs"), \
             patch("kvm_vm.domain_exists", return_value=True), \
             patch("kvm_vm.load_state", return_value={"definition": str(def_file), "disk": str(disk)}), \
             patch("kvm_vm.domain_state", return_value="running"), \
             patch("kvm_vm.validate_network_attachment"), \
             patch("kvm_vm.acquire_base_image", return_value=mock_base), \
             patch("kvm_vm.make_disk_from_base") as mock_make_disk, \
             patch("kvm_vm.restore_selinux"), \
             patch("kvm_vm.run", side_effect=lambda cmd, **kw: lifecycle_probe(cmd, disk, **kw)) as mock_run, \
             patch("kvm_vm.undefine_domain") as mock_undefine, \
             patch("kvm_vm.make_cloud_files", return_value=(None, None, None, "iid-123")), \
             patch("kvm_vm.define_vm") as mock_define, \
             patch("kvm_vm.save_state") as mock_save:

            # Make make_disk_from_base create the tmp_disk so tmp_disk.replace succeeds
            def fake_make_disk(base, target, gib):
                target.touch()
            mock_make_disk.side_effect = fake_make_disk

            ret = kvm_vm.cmd_reinstall(args)
            assert ret == 0

            # Verifications
            mock_make_disk.assert_called_once()
            called_tmp_disk = mock_make_disk.call_args[0][1]
            assert str(called_tmp_disk).endswith(".reinstall.tmp")

            mock_run.assert_any_call(["virsh", "-c", kvm_vm.LIBVIRT_URI, "destroy", "test01"])
            mock_undefine.assert_called_once_with("test01")
            mock_define.assert_called_once()
            mock_save.assert_called_once()
            saved_cfg = mock_save.call_args[0][0]
            assert saved_cfg["storage"]["image"]["distro"] == "rocky9"
            assert saved_cfg["network"]["mac"] == "52:54:00:99:88:77"

    def test_make_disk_failure_does_not_destroy_or_undefine_vm(self, tmp_path):
        raw = _minimal_raw()
        def_file = tmp_path / "test01.yaml"
        kvm_vm.yaml_dump(def_file, raw)

        disk = tmp_path / "test01.qcow2"
        disk.touch()

        args = MagicMock()
        args.name = "test01"
        args.os = "debian13"
        args.image_url = None
        args.image_path = None
        args.os_variant = None
        args.dry_run = False
        args.yes = True
        args.force = True
        args.refresh_image = False
        args.no_start = False

        mock_base = tmp_path / "base.qcow2"
        mock_base.touch()

        with patch("kvm_vm.require_commands"), \
             patch("kvm_vm.require_cloud_seed_generator"), \
             patch("kvm_vm.ensure_dirs"), \
             patch("kvm_vm.domain_exists", return_value=True), \
             patch("kvm_vm.load_state", return_value={"definition": str(def_file), "disk": str(disk)}), \
             patch("kvm_vm.domain_state", return_value="running"), \
             patch("kvm_vm.validate_network_attachment"), \
             patch("kvm_vm.acquire_base_image", return_value=mock_base), \
             patch("kvm_vm.make_disk_from_base", side_effect=kvm_vm.KVMError("Out of disk space")), \
             patch("kvm_vm.run", side_effect=lambda cmd, **kw: lifecycle_probe(cmd, disk, **kw)) as mock_run, \
             patch("kvm_vm.undefine_domain") as mock_undefine:

            with pytest.raises(kvm_vm.KVMError, match="Out of disk space"):
                kvm_vm.cmd_reinstall(args)

            # Crucial assertion: VM was NOT destroyed and NOT undefined!
            assert all(call.args[0][3] not in ("destroy", "undefine")
                       for call in mock_run.call_args_list if call.args[0][0] == "virsh")
            mock_undefine.assert_not_called()
            # Original disk still exists
            assert disk.exists()


# --- distro support tests ---

class TestSupportedDistros:
    @pytest.mark.parametrize("distro", [
        "debian12", "debian13",
        "ubuntu24.04", "ubuntu26.04",
        "rocky8", "rocky9", "rocky10",
        "almalinux8", "almalinux9", "almalinux10", "almalinux10-v2",
    ])
    def test_distro_metadata_complete(self, distro):
        assert distro in kvm_vm.DISTROS
        meta = kvm_vm.DISTROS[distro]
        assert meta["url"].startswith("https://")
        assert meta["cache"].endswith((".img", ".qcow2"))
        # Own release first; fallbacks are older releases that are aliases too.
        assert meta["os_variants"][0] == distro.partition("-")[0]
        assert all(variant in kvm_vm.DISTROS for variant in meta["os_variants"])

    def test_almalinux10_v2_is_a_separate_generic_cloud_image(self):
        meta = kvm_vm.DISTROS["almalinux10-v2"]
        assert meta["cache"] == "AlmaLinux-10-GenericCloud-latest.x86_64_v2.qcow2"
        assert meta["url"] == "https://repo.almalinux.org/almalinux/10/cloud/x86_64_v2/images/" + meta["cache"]
        standard = kvm_vm.DISTROS["almalinux10"]
        assert standard["cache"] == "AlmaLinux-10-GenericCloud-latest.x86_64.qcow2"
        assert meta["os_variants"] == standard["os_variants"] == ["almalinux10", "almalinux9"]

    @pytest.mark.parametrize("distro", [
        "debian12", "ubuntu26.04", "rocky8", "rocky10", "almalinux8", "almalinux10", "almalinux10-v2",
    ])
    def test_new_distros_normalize_definition(self, distro):
        raw = _minimal_raw(storage={"image": {"distro": distro}})
        cfg = kvm_vm.normalize_definition(raw)
        assert cfg["storage"]["image"]["distro"] == distro

    @pytest.mark.parametrize("distro", [
        "debian12", "ubuntu26.04", "rocky8", "rocky10", "almalinux8", "almalinux10", "almalinux10-v2",
    ])
    def test_new_distros_apply_os_override(self, distro):
        raw = _minimal_raw()
        kvm_vm.apply_os_override(raw, os_arg=distro)
        assert raw["storage"]["image"]["distro"] == distro
        assert raw["vm"]["os_variant"] == distro


def osinfo_host(monkeypatch, known):
    """Simulate a host whose libosinfo knows the given short IDs; record virt-install."""
    commands = []
    monkeypatch.setattr(kvm_vm.shutil, "which",
                        lambda name: None if name == "osinfo-query" and known is None else name)

    def host(cmd, **kwargs):
        commands.append(cmd)
        stdout = ""
        if cmd[0] == "osinfo-query":
            rows = [f" {short:<20} | Some OS | 1 | http://example.org/{short}" for short in known]
            stdout = "\n".join([" Short ID | Name | Version | ID", "----+----+----+----"] + rows)
        return subprocess.CompletedProcess(cmd, 0, stdout, "")

    monkeypatch.setattr(kvm_vm.subprocess, "run", host)
    return commands


def installed_variant(commands):
    install = next(cmd for cmd in commands if cmd[0] == "virt-install")
    return install[install.index("--os-variant") + 1]


@pytest.mark.parametrize("requested, expected", [(None, "q35"), ("pc", "pc"), ("pc-q35-9.2", "pc-q35-9.2")])
def test_define_vm_passes_machine(tmp_path, monkeypatch, requested, expected):
    commands = osinfo_host(monkeypatch, ["ubuntu24.04"])
    raw = _minimal_raw()
    if requested is not None:
        raw["vm"]["machine"] = requested
    cfg = kvm_vm.normalize_definition(raw)
    kvm_vm.define_vm(cfg, tmp_path / "disk.qcow2", tmp_path / "seed.img", no_start=True)
    install = next(cmd for cmd in commands if cmd[0] == "virt-install")
    assert install.count("--machine") == 1
    assert install[install.index("--machine") + 1] == expected


class TestOsVariantChoice:
    def define(self, tmp_path, raw):
        cfg = kvm_vm.normalize_definition(raw)
        cfg["network"]["mac"] = "52:54:00:00:00:01"
        kvm_vm.define_vm(cfg, tmp_path / "disk.qcow2", tmp_path / "seed.img", no_start=True)

    @pytest.mark.parametrize("known, expected", [
        (["rocky10", "rocky9"], "rocky10"),
        (["rocky9"], "rocky9"),
        (["almalinux9"], "generic"),
        (None, "generic"),  # osinfo-query is not installed
    ])
    def test_alias_uses_first_variant_the_host_knows(self, tmp_path, monkeypatch, known, expected):
        commands = osinfo_host(monkeypatch, known)
        self.define(tmp_path, _minimal_raw(storage={"image": {"distro": "rocky10"}}))
        assert installed_variant(commands) == expected

    @pytest.mark.parametrize("known", [["almalinux10", "almalinux9"], ["almalinux9"]])
    def test_v2_image_uses_almalinux_release_id(self, tmp_path, monkeypatch, known):
        commands = osinfo_host(monkeypatch, known)
        monkeypatch.setenv("KVM_VM_OS", "almalinux10-v2")
        cfg = kvm_vm.normalize_definition(_minimal_raw())
        assert cfg["storage"]["image"]["distro"] == "almalinux10-v2"
        assert kvm_vm.rhel_family(cfg)
        kvm_vm.define_vm(cfg, tmp_path / "disk.qcow2", tmp_path / "seed.img", no_start=True)
        assert installed_variant(commands) == known[0]

    def test_fallback_is_logged(self, tmp_path, monkeypatch, caplog):
        osinfo_host(monkeypatch, ["ubuntu24.04"])
        self.define(tmp_path, _minimal_raw(storage={"image": {"distro": "ubuntu26.04"}}))
        assert "'ubuntu26.04' not available on this host; using 'ubuntu24.04'" in caplog.text

    def test_every_way_of_choosing_an_alias_gives_the_same_variant(self, tmp_path, monkeypatch):
        commands = osinfo_host(monkeypatch, ["rocky9"])
        self.define(tmp_path, _minimal_raw(storage={"image": {"distro": "rocky10"}}))
        monkeypatch.setenv("KVM_VM_OS", "rocky10")
        self.define(tmp_path, _minimal_raw(vm={"name": "test01", "os_variant": "ubuntu24.04"}))
        monkeypatch.delenv("KVM_VM_OS")
        reinstalled = _minimal_raw(vm={"name": "test01", "os_variant": "ubuntu24.04"})
        kvm_vm.apply_os_override(reinstalled, os_arg="rocky10")
        self.define(tmp_path, reinstalled)
        installs = [cmd for cmd in commands if cmd[0] == "virt-install"]
        assert [installed_variant([cmd]) for cmd in installs] == ["rocky9"] * 3

    def test_explicit_variant_wins_over_the_image_alias(self, tmp_path, monkeypatch):
        commands = osinfo_host(monkeypatch, ["rocky10", "rocky9", "rocky8"])
        self.define(tmp_path, _minimal_raw(vm={"name": "test01", "os_variant": "rocky8"},
                                           storage={"image": {"distro": "rocky10"}}))
        assert installed_variant(commands) == "rocky8"

    def test_explicit_variant_naming_an_alias_uses_its_fallbacks(self, tmp_path, monkeypatch):
        commands = osinfo_host(monkeypatch, ["ubuntu24.04"])
        self.define(tmp_path, _minimal_raw(vm={"name": "test01", "os_variant": "ubuntu26.04"},
                                           storage={"image": {"path": "/srv/images/custom.qcow2"}}))
        assert installed_variant(commands) == "ubuntu24.04"

    def test_unknown_explicit_variant_falls_back_to_generic(self, tmp_path, monkeypatch):
        commands = osinfo_host(monkeypatch, ["rocky9"])
        self.define(tmp_path, _minimal_raw(vm={"name": "test01", "os_variant": "centos-stream9"}))
        assert installed_variant(commands) == "generic"

    def test_custom_image_without_variant_uses_generic(self, tmp_path, monkeypatch):
        commands = osinfo_host(monkeypatch, ["rocky9"])
        self.define(tmp_path, _minimal_raw(storage={"image": {"url": "https://example.org/x.qcow2"}}))
        assert installed_variant(commands) == "generic"
        assert not any(cmd[0] == "osinfo-query" for cmd in commands)


# --- get_ips() & cmd_list() ---

VHOST_PB_DOMIFLIST = """\
 Interface   Type     Source   Model    MAC
-----------------------------------------------------------
 vnet0       bridge   br0      virtio   52:54:00:31:d8:72
"""

VHOST_PB_AGENT_DOMIFADDR = """\
 Name       MAC address          Protocol     Address
-------------------------------------------------------------------------------
 lo         00:00:00:00:00:00    ipv4         127.0.0.1/8
 -          -                    ipv6         ::1/128
 enp1s0     52:54:00:31:d8:72    ipv4         100.180.220.60/29
 -          -                    ipv6         fe80::5054:ff:fe31:d872/64
 docker0    02:42:ac:11:00:01    ipv4         172.17.0.1/16
 -          -                    ipv6         fe80::30dd:f0ff:feed:411f/64
 br-5c1f42  02:42:5c:1f:42:01    ipv4         172.18.0.1/16
 -          -                    ipv6         fe80::5c1f:42ff:fe01:490e/64
 veth1a2b   fe:4a:c4:11:cb:c2    ipv6         fe80::a44a:c4ff:fe11:cbc2/64
"""


class TestGetIpsAndCmdList:
    def test_get_ips_filters_loopback_link_local_and_docker_bridges(self, monkeypatch):
        def fake_run(cmd, **kwargs):
            if cmd[3] == "domiflist":
                return subprocess.CompletedProcess(cmd, 0, VHOST_PB_DOMIFLIST, "")
            if cmd[3] == "domifaddr" and "agent" in cmd:
                return subprocess.CompletedProcess(cmd, 0, VHOST_PB_AGENT_DOMIFADDR, "")
            return subprocess.CompletedProcess(cmd, 1, "", "")

        monkeypatch.setattr(kvm_vm, "run", fake_run)
        assert kvm_vm.get_ips("vhost-pb") == ["100.180.220.60"]
        assert kvm_vm.get_ips("vhost-pb", include_cidr=True) == ["100.180.220.60/29"]

    def test_get_ips_orders_ipv4_before_global_ipv6_and_deduplicates_across_sources(self, monkeypatch):
        agent_out = """\
 Name       MAC address          Protocol     Address
-------------------------------------------------------------------------------
 enp1s0     52:54:00:31:d8:72    ipv6         2001:db8::10/64
 enp1s0     52:54:00:31:d8:72    ipv4         100.180.220.60/29
"""
        arp_out = """\
 Name       MAC address          Protocol     Address
-------------------------------------------------------------------------------
 vnet0      52:54:00:31:d8:72    ipv4         100.180.220.60/0
"""

        def fake_run(cmd, **kwargs):
            if cmd[3] == "domiflist":
                return subprocess.CompletedProcess(cmd, 0, VHOST_PB_DOMIFLIST, "")
            if cmd[3] == "domifaddr" and "agent" in cmd:
                return subprocess.CompletedProcess(cmd, 0, agent_out, "")
            if cmd[3] == "domifaddr" and "arp" in cmd:
                return subprocess.CompletedProcess(cmd, 0, arp_out, "")
            return subprocess.CompletedProcess(cmd, 1, "", "")

        monkeypatch.setattr(kvm_vm, "run", fake_run)
        assert kvm_vm.get_ips("vhost-pb") == ["100.180.220.60", "2001:db8::10"]
        assert kvm_vm.get_ips("vhost-pb", include_cidr=True) == ["100.180.220.60/29", "2001:db8::10/64"]

    def test_cmd_list_multiline_aligned_ips(self, monkeypatch, capsys):
        monkeypatch.setattr(kvm_vm, "require_commands", lambda cmds: None)
        monkeypatch.setattr(kvm_vm, "virsh_names", lambda: ["vhost-pb", "db01"])
        monkeypatch.setattr(kvm_vm, "load_state", lambda name: {"name": name} if name == "vhost-pb" else None)
        monkeypatch.setattr(
            kvm_vm,
            "dominfo_map",
            lambda name: {
                "State": "running" if name == "vhost-pb" else "shut off",
                "Autostart": "enable" if name == "vhost-pb" else "disable",
                "CPU(s)": "20" if name == "vhost-pb" else "4",
                "Max memory": "51200000 KiB" if name == "vhost-pb" else "4194304 KiB",
            },
        )
        monkeypatch.setattr(
            kvm_vm,
            "get_ips",
            lambda name: ["100.180.220.60", "10.0.0.15"] if name == "vhost-pb" else [],
        )

        args = argparse.Namespace(managed=False, ips=True)
        assert kvm_vm.cmd_list(args) == 0
        lines = capsys.readouterr().out.splitlines()
        assert len(lines) == 5
        ip_col = lines[0].index("IP")
        assert lines[2].startswith("vhost-pb")
        assert lines[2][ip_col:].strip() == "100.180.220.60"
        assert lines[3][:ip_col].strip() == ""
        assert lines[3][ip_col:].strip() == "10.0.0.15"
        assert lines[4].startswith("db01")
        assert lines[4][ip_col:].strip() == "-"


def _deny_state_dir_mkdir(monkeypatch):
    real_mkdir = Path.mkdir

    def denied(self, *args, **kwargs):
        if self == kvm_vm.STATE_DIR or self.name == ".lifecycle-lock":
            raise PermissionError(13, "Permission denied", str(self))
        return real_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", denied)


def test_shipped_commands_are_executable():
    root = Path(__file__).resolve().parent.parent
    for name in ("kvm-vm", "tools/kvm-vm-bridge", "tools/kvm-vm-check", "tools/kvm-vm-forward", "tools/kvm-vm-nat-ip"):
        path = root / name
        assert path.is_file()
        assert path.stat().st_mode & 0o111, f"{name} must be executable so a fresh checkout can run it"


def test_lifecycle_lock_permission_is_a_clear_error(monkeypatch):
    _deny_state_dir_mkdir(monkeypatch)
    with pytest.raises(kvm_vm.KVMError, match="Cannot create the lifecycle lock") as caught:
        kvm_vm.cmd_create(MagicMock())
    assert "Permission denied" in str(caught.value)
    assert "dry-run" in str(caught.value)
    assert not (kvm_vm.STATE_DIR / ".lifecycle-lock").exists()


def test_main_prints_lock_permission_without_a_traceback(monkeypatch, capsys):
    _deny_state_dir_mkdir(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["kvm-vm", "create", "missing.yaml", "--dry-run"])
    # pytest already configured logging, so basicConfig in main() is a no-op.
    # Attach the same stderr format a normal run uses and read that.
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        code = kvm_vm.main()
    finally:
        root.removeHandler(handler)
    assert code == 1
    err = stream.getvalue() + capsys.readouterr().err
    assert "ERROR: Cannot create the lifecycle lock" in err
    assert "Traceback" not in err
    assert "PermissionError" not in err


def _create_args(tmp_path, monkeypatch, raw, *, dry_run=True):
    for attr in ("VM_DIR", "CLOUD_DIR", "DEF_DIR", "BASE_DIR"):
        path = tmp_path / attr
        path.mkdir()
        monkeypatch.setattr(kvm_vm, attr, path)
    definition = tmp_path / "vm.yaml"
    kvm_vm.yaml_dump(definition, raw)
    for name in ("require_commands", "require_cloud_seed_generator", "ensure_dirs",
                 "validate_network_attachment"):
        monkeypatch.setattr(kvm_vm, name, lambda *args, **kwargs: None)
    monkeypatch.setattr(kvm_vm, "domain_exists", lambda name: False)
    monkeypatch.setattr(kvm_vm, "existing_macs", lambda: set())
    monkeypatch.setattr(kvm_vm, "run", lambda *args, **kwargs: subprocess.CompletedProcess([], 0, "", ""))
    return kvm_vm.build_parser().parse_args(["create", str(definition)] + (["--dry-run"] if dry_run else ["--yes"]))


def test_v2_default_create_accepts_home_key_in_plain_yaml(tmp_path, monkeypatch):
    monkeypatch.setattr(kvm_vm, "local_cpu_flags", lambda: kvm_vm.X86_V2)
    monkeypatch.setattr(kvm_vm, "HOST_CONFIG", {})
    monkeypatch.setattr(kvm_vm, "PROVISIONING_DIR", tmp_path / "provisioning")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("SUDO_USER", raising=False)
    (tmp_path / "test.pub").write_text("ssh-ed25519 AAAA test\n")
    raw = _minimal_raw(storage={}, cloud_init={"ssh_authorized_keys": ["file:~/test.pub"]})
    args = _create_args(tmp_path, monkeypatch, raw)
    assert kvm_vm.cmd_create(args) == 0
    cfg = kvm_vm.normalize_definition(raw)
    policy = kvm_vm.project_provisioning(cfg, tmp_path, new_vm=True)
    assert policy["image"]["distro"] == "almalinux10-v2"
    assert policy["cloud_init"]["ssh_authorized_keys"] == ["file:" + str(tmp_path / "test.pub")]
    with pytest.raises(kvm_vm.KVMError, match="before migration"):
        kvm_vm.project_provisioning(cfg, tmp_path)


@pytest.mark.parametrize("dry_run", [True, False])
def test_create_checks_effective_image_before_download(tmp_path, monkeypatch, dry_run):
    args = _create_args(tmp_path, monkeypatch, _minimal_raw(), dry_run=dry_run)
    monkeypatch.setenv("KVM_VM_OS", "almalinux10")
    monkeypatch.setattr(kvm_vm, "local_cpu_flags", lambda: kvm_vm.X86_V2)
    monkeypatch.setattr(kvm_vm, "acquire_base_image", lambda *args: pytest.fail("unexpected download"))
    with pytest.raises(kvm_vm.KVMError, match="almalinux10 requires x86-64-v3.*almalinux10-v2"):
        kvm_vm.cmd_create(args)
    assert not list(kvm_vm.VM_DIR.iterdir())


@pytest.mark.parametrize("dry_run", [True, False])
def test_legacy_reinstall_checks_override_before_stop(reinstall_machine, monkeypatch, dry_run):
    m = reinstall_machine
    m["power"] = "running"
    m["args"].os = "rocky10"
    m["args"].force = True
    m["args"].dry_run = dry_run
    monkeypatch.setattr(kvm_vm, "local_cpu_flags", lambda: kvm_vm.X86_V2)
    monkeypatch.setattr(kvm_vm, "acquire_base_image", lambda *args: pytest.fail("unexpected download"))
    with pytest.raises(kvm_vm.KVMError, match="rocky10 requires x86-64-v3"):
        kvm_vm.cmd_reinstall(m["args"])
    assert m["defined"] and m["power"] == "running"
    for path, contents in m["originals"].items():
        assert path.read_bytes() == contents


def test_create_dry_run_rejects_disk_smaller_than_cached_image(tmp_path, monkeypatch):
    raw = _minimal_raw(storage={"image": {"distro": "debian12"}, "disk_gib": 1})
    args = _create_args(tmp_path, monkeypatch, raw)
    cached = kvm_vm.BASE_DIR / kvm_vm.DISTROS["debian12"]["cache"]
    cached.write_bytes(b"cached")
    monkeypatch.setattr(
        kvm_vm, "qemu_img_info",
        lambda path, **kwargs: {"format": "qcow2", "virtual-size": 3 * 1024**3},
    )
    with pytest.raises(kvm_vm.KVMError, match="Requested disk 1 GiB is smaller than base image virtual size 3.0 GiB"):
        kvm_vm.cmd_create(args)
    assert not (kvm_vm.VM_DIR / "test01.qcow2").exists()


def test_create_dry_run_skips_size_check_when_the_image_is_not_cached(tmp_path, monkeypatch, capsys):
    raw = _minimal_raw(storage={"image": {"distro": "debian12"}, "disk_gib": 1})
    args = _create_args(tmp_path, monkeypatch, raw)

    def fail_info(path, **kwargs):
        raise AssertionError("dry-run must not inspect a missing image")

    monkeypatch.setattr(kvm_vm, "qemu_img_info", fail_info)
    assert kvm_vm.cmd_create(args) == 0
    assert "dry-run: all pre-flight checks passed" in capsys.readouterr().out


def test_creation_failure_with_no_files_does_not_claim_they_were_retained(caplog):
    caplog.set_level(logging.ERROR)
    disk = kvm_vm.VM_DIR / "absent.qcow2"
    kvm_vm.cleanup_unpublished_creation("absent", disk, {})
    assert "Nothing from this attempt was retained" in caplog.text
    assert "retained for manual recovery" not in caplog.text


def test_reinstall_dry_run_rejects_disk_smaller_than_cached_image(reinstall_machine):
    definition = kvm_vm.DEF_DIR / "test01.yaml"
    raw = kvm_vm.yaml_load(definition)
    raw["storage"]["disk_gib"] = 1
    kvm_vm.yaml_dump(definition, raw)
    reinstall_machine["args"].dry_run = True
    with pytest.raises(kvm_vm.KVMError, match="smaller than base image virtual size 20.0 GiB"):
        kvm_vm.cmd_reinstall(reinstall_machine["args"])
    assert reinstall_machine["disk"].read_bytes() == b"original guest data"


def test_clone_dry_run_rejects_disk_smaller_than_the_source(reinstall_machine):
    target = Path(reinstall_machine["args"].definition)
    raw = kvm_vm.yaml_load(target)
    raw.setdefault("storage", {})["disk_gib"] = 1
    kvm_vm.yaml_dump(target, raw)
    reinstall_machine["args"].dry_run = True
    with pytest.raises(kvm_vm.KVMError, match="Clone target disk 1 GiB is smaller than source virtual size 20.0 GiB"):
        kvm_vm.cmd_clone(reinstall_machine["args"])


def test_clone_size_failure_does_not_claim_new_files_were_retained(reinstall_machine, caplog):
    caplog.set_level(logging.ERROR)
    target = Path(reinstall_machine["args"].definition)
    raw = kvm_vm.yaml_load(target)
    raw.setdefault("storage", {})["disk_gib"] = 1
    kvm_vm.yaml_dump(target, raw)
    with pytest.raises(kvm_vm.KVMError, match="smaller than source virtual size"):
        kvm_vm.cmd_clone(reinstall_machine["args"])
    assert "retained for manual recovery" not in caplog.text
    assert not (kvm_vm.VM_DIR / "clone01.qcow2").exists()


def test_create_size_failure_after_download_does_not_claim_files_were_kept(tmp_path, monkeypatch, caplog):
    raw = _minimal_raw(storage={"image": {"distro": "debian12"}, "disk_gib": 1})
    args = _create_args(tmp_path, monkeypatch, raw, dry_run=False)
    base = tmp_path / "downloaded.qcow2"
    base.write_bytes(b"image")
    monkeypatch.setattr(kvm_vm, "acquire_base_image", lambda *a, **k: base)
    monkeypatch.setattr(
        kvm_vm, "qemu_img_info",
        lambda path, **kwargs: {"format": "qcow2", "virtual-size": 3 * 1024**3},
    )
    caplog.set_level(logging.ERROR)
    with pytest.raises(kvm_vm.KVMError, match="smaller than base image virtual size 3.0 GiB"):
        kvm_vm.cmd_create(args)
    assert "Nothing from this attempt was retained" in caplog.text
    assert "retained for manual recovery" not in caplog.text
    assert not (kvm_vm.VM_DIR / "test01.qcow2").exists()


def _forward_facts(**overrides):
    facts = {
        "br_netfilter": True,
        "call_iptables": "1",
        "readable": True,
        "format": "iptables",
        "rules": "-P FORWARD DROP\n-A FORWARD -j DOCKER-USER\n",
    }
    facts.update(overrides)
    return facts


def test_bridge_forward_warning_when_policy_drops_guest_ipv4():
    message = kvm_vm.bridged_ipv4_forward_warning("br0", _forward_facts())
    assert message is not None
    assert "likely to be dropped" in message
    assert "-i br0" in message
    assert "-o br0" in message
    assert "policy to ACCEPT" in message


def _sysctl_reader(values):
    def read(path):
        text = str(path)
        # Longer suffix first: "nf_call_iptables" is also a suffix of the
        # global "bridge-nf-call-iptables" path.
        for suffix, value in sorted(values.items(), key=lambda item: len(item[0]), reverse=True):
            if text.endswith(suffix):
                return value
        return None
    return read


def test_per_bridge_nf_call_iptables_zero_does_not_disable_global(monkeypatch):
    monkeypatch.setattr(kvm_vm, "_read_sysctl", _sysctl_reader({
        "bridge-nf-call-iptables": "1",
        "nf_call_iptables": "0",
    }))
    assert kvm_vm.bridge_calls_iptables("br0") == "1"


def test_either_iptables_knob_enables_filtering(monkeypatch):
    monkeypatch.setattr(kvm_vm, "_read_sysctl", _sysctl_reader({
        "bridge-nf-call-iptables": "0",
        "nf_call_iptables": "1",
    }))
    assert kvm_vm.bridge_calls_iptables("br0") == "1"
    monkeypatch.setattr(kvm_vm, "_read_sysctl", _sysctl_reader({
        "bridge-nf-call-iptables": "0",
        "nf_call_iptables": "0",
    }))
    assert kvm_vm.bridge_calls_iptables("br0") == "0"
    monkeypatch.setattr(kvm_vm, "_read_sysctl", _sysctl_reader({
        "bridge-nf-call-iptables": None,
        "nf_call_iptables": "0",
    }))
    assert kvm_vm.bridge_calls_iptables("br0") is None


def test_existing_bridge_with_per_bridge_zero_still_warns(monkeypatch):
    monkeypatch.setattr(kvm_vm, "_read_sysctl", _sysctl_reader({
        "bridge-nf-call-iptables": "1",
        "nf_call_iptables": "0",
    }))
    real_exists = Path.exists

    def exists(self):
        if self == Path("/sys/module/br_netfilter"):
            return True
        return real_exists(self)

    monkeypatch.setattr(Path, "exists", exists)
    monkeypatch.setattr(kvm_vm, "read_forward_filter_facts", lambda bridge: _forward_facts())
    message = kvm_vm.bridged_ipv4_forward_warning("br0")
    assert message is not None
    assert "likely to be dropped" in message


def test_bridge_forward_warning_stays_quiet_when_the_bridge_is_allowed():
    rules = "-P FORWARD DROP\n-A FORWARD -i br0 -j ACCEPT\n-A FORWARD -o br0 -j ACCEPT\n"
    assert kvm_vm.bridged_ipv4_forward_warning("br0", _forward_facts(rules=rules)) is None
    assert kvm_vm.bridged_ipv4_forward_warning("br0", _forward_facts(br_netfilter=False)) is None
    assert kvm_vm.bridged_ipv4_forward_warning("br0", _forward_facts(call_iptables="0")) is None
    assert kvm_vm.bridged_ipv4_forward_warning("br0", _forward_facts(rules="-P FORWARD ACCEPT\n")) is None


def test_bridge_forward_warning_when_only_one_direction_is_accepted():
    rules = "-P FORWARD DROP\n-A FORWARD -o br0 -j ACCEPT\n"
    message = kvm_vm.bridged_ipv4_forward_warning("br0", _forward_facts(rules=rules))
    assert message is not None
    assert "-i br0" in message


def test_validate_bridge_warns_and_still_accepts_an_existing_bridge(monkeypatch, caplog):
    monkeypatch.setattr(kvm_vm.shutil, "which", lambda name: "/sbin/ip" if name == "ip" else None)
    monkeypatch.setattr(
        kvm_vm, "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, "", ""),
    )
    monkeypatch.setattr(kvm_vm, "bridged_ipv4_forward_warning", lambda bridge: "guest IPv4 on br0 would be dropped")
    caplog.set_level(logging.WARNING)
    kvm_vm.validate_bridge("br0")
    assert "guest IPv4 on br0 would be dropped" in caplog.text


def test_validate_bridge_still_rejects_a_missing_bridge(monkeypatch):
    monkeypatch.setattr(kvm_vm.shutil, "which", lambda name: "/sbin/ip" if name == "ip" else None)

    def missing(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, "", "Device does not exist")

    monkeypatch.setattr(kvm_vm, "run", missing)
    with pytest.raises(kvm_vm.KVMError, match="Bridge/interface not found: br0"):
        kvm_vm.validate_bridge("br0")



@pytest.mark.parametrize("answer", ["", "y", "YES", " yes ", "n", "no", "invalid", None])
def test_create_confirmation(stale_create, monkeypatch, capsys, answer):
    args, manifest, disk = stale_create
    args.yes = False
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    acquire = MagicMock(wraps=kvm_vm.acquire_base_image)
    monkeypatch.setattr(kvm_vm, "acquire_base_image", acquire)

    def confirm(prompt):
        assert prompt == "Create VM 'test01'? [Y/n] "
        assert not disk.exists()
        acquire.assert_not_called()
        assert json.loads(manifest.read_text())["instance_id"] == "old"
        preview = capsys.readouterr().out
        assert "machine: q35" in preview
        assert "Validation and pre-flight checks passed." in preview
        if answer is None:
            raise EOFError
        return answer

    monkeypatch.setattr("builtins.input", confirm)
    if answer in ("", "y", "YES", " yes "):
        assert kvm_vm.cmd_create(args) == 0
        assert disk.exists()
        acquire.assert_called_once()
    else:
        with pytest.raises(kvm_vm.KVMError, match="Create cancelled"):
            kvm_vm.cmd_create(args)
        acquire.assert_not_called()
        assert not disk.exists()
        assert not (kvm_vm.CLOUD_DIR / "test01").exists()
        assert json.loads(manifest.read_text())["instance_id"] == "old"
    assert not (kvm_vm.STATE_DIR / ".lifecycle-lock").exists()


@pytest.mark.parametrize("yes,dry_run", [(False, False), (True, False), (False, True), (True, True)])
def test_create_noninteractive_policy(stale_create, monkeypatch, yes, dry_run):
    args, manifest, disk = stale_create
    args.yes, args.dry_run = yes, dry_run
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr("builtins.input", MagicMock(side_effect=AssertionError("must not prompt")))
    if yes or dry_run:
        assert kvm_vm.cmd_create(args) == 0
    else:
        with pytest.raises(kvm_vm.KVMError, match="without --yes in non-interactive mode"):
            kvm_vm.cmd_create(args)
    assert disk.exists() == (yes and not dry_run)


@pytest.mark.parametrize("yes", [False, True])
@pytest.mark.parametrize("failure", ["definition", "ssh", "host", "artifact"])
def test_create_validation_failure_never_prompts_or_provisions(tmp_path, monkeypatch, yes, failure):
    raw = _minimal_raw()
    if failure == "definition":
        raw["vm"]["machine"] = "invalid machine"
    elif failure == "ssh":
        raw.setdefault("cloud_init", {})["ssh_authorized_keys"] = ["file:missing.pub"]
    args = _create_args(tmp_path, monkeypatch, raw, dry_run=False)
    args.yes = yes
    if failure == "host":
        monkeypatch.setattr(kvm_vm, "validate_network_attachment", MagicMock(side_effect=kvm_vm.KVMError("host failure")))
    if failure == "artifact":
        (kvm_vm.VM_DIR / "test01.qcow2").write_bytes(b"existing")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    prompt = MagicMock(side_effect=AssertionError("must not prompt"))
    acquire = MagicMock(side_effect=AssertionError("must not acquire image"))
    monkeypatch.setattr("builtins.input", prompt)
    monkeypatch.setattr(kvm_vm, "acquire_base_image", acquire)
    with pytest.raises(kvm_vm.KVMError):
        kvm_vm.cmd_create(args)
    prompt.assert_not_called()
    acquire.assert_not_called()
    assert not (kvm_vm.CLOUD_DIR / "test01").exists()


@pytest.mark.parametrize('reference', [['@create-target'], ['--template', 'create-target']])
def test_create_template_dry_run_uses_resolver(tmp_path, monkeypatch, capsys, reference):
    args = _create_args(tmp_path, monkeypatch, _minimal_raw())
    vendor = tmp_path / 'vendor'
    vendor.mkdir()
    shutil.copy2(args.definition, vendor / 'create-target.yaml')
    monkeypatch.setattr(kvm_vm, 'TEMPLATE_DIR', tmp_path / 'missing-local')
    monkeypatch.setattr(kvm_vm, 'BUILTIN_TEMPLATE_DIR', vendor)
    args = kvm_vm.build_parser().parse_args(['create', *reference, '--dry-run'])
    assert kvm_vm.cmd_create(args) == 0
    preview = kvm_vm.yaml.safe_load(capsys.readouterr().out.split('passed\n', 1)[1])
    assert preview['vm']['name'] == 'test01'
    assert not (kvm_vm.VM_DIR / 'test01.qcow2').exists()


@pytest.mark.parametrize('reference', [['@clone-target'], ['--template', 'clone-target']])
def test_clone_template_saves_source(reinstall_machine, monkeypatch, reference):
    machine = reinstall_machine
    vendor = Path(machine['args'].definition).parent / 'vendor'
    vendor.mkdir()
    path = vendor / 'clone-target.yaml'
    shutil.copy2(machine['args'].definition, path)
    original = path.read_bytes()
    monkeypatch.setattr(kvm_vm, 'TEMPLATE_DIR', vendor.parent / 'missing-local')
    monkeypatch.setattr(kvm_vm, 'BUILTIN_TEMPLATE_DIR', vendor)
    machine['install_succeeds'] = True
    args = kvm_vm.build_parser().parse_args(['clone', 'test01', *reference, '--no-start'])
    assert kvm_vm.cmd_clone(args) == 0
    assert kvm_vm.load_state('clone01')['definition_source'] == str(path)
    assert path.read_bytes() == original


def test_create_template_saves_effective_definition(stale_create, monkeypatch, tmp_path):
    args, manifest, disk = stale_create
    vendor = tmp_path / 'vendor'
    vendor.mkdir()
    path = vendor / 'create-target.yaml'
    shutil.copy2(args.definition, path)
    before = path.read_bytes()
    monkeypatch.setattr(kvm_vm, 'TEMPLATE_DIR', tmp_path / 'missing-local')
    monkeypatch.setattr(kvm_vm, 'BUILTIN_TEMPLATE_DIR', vendor)
    monkeypatch.setattr(kvm_vm, 'resolve_ssh_keys', lambda keys, directory: ['ssh-ed25519 AAAA resolved'])
    args = kvm_vm.build_parser().parse_args(['create', '@create-target', '--yes', '--no-start'])
    assert kvm_vm.cmd_create(args) == 0
    assert json.loads(manifest.read_text())['definition_source'] == str(path)
    assert disk.read_bytes() == b'new disk'
    saved = kvm_vm.DEF_DIR / 'test01.yaml'
    assert kvm_vm.yaml_load(saved)['cloud_init']['ssh_authorized_keys'] == ['ssh-ed25519 AAAA resolved']
    assert path.read_bytes() == before


def test_clone_dry_run_rejects_dangling_destination(reinstall_machine):
    target = kvm_vm.VM_DIR / "clone01.qcow2"
    target.symlink_to(target.with_suffix(".missing"))
    args = reinstall_machine["args"]
    args.dry_run = True
    with pytest.raises(kvm_vm.KVMError, match="Existing artifacts"):
        kvm_vm.cmd_clone(args)
    assert target.is_symlink()
