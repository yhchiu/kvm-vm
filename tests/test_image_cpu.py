"""Offline CPU and cloud image compatibility checks."""

import subprocess

import pytest

from test_unit import _minimal_raw, kvm_vm as vm


V2 = set("cx16 lahf_lm popcnt pni sse4_1 sse4_2 ssse3".split())
V3 = V2.union("avx avx2 bmi1 bmi2 f16c fma abm movbe xsave".split())


def definition(distro, cpu="host-passthrough"):
    return vm.normalize_definition(_minimal_raw(
        vm={"name": "test01", "cpu": cpu}, storage={"image": {"distro": distro}}))


def test_cpuinfo_uses_common_flags_and_linux_spellings(tmp_path, monkeypatch):
    path = tmp_path / "cpuinfo"
    path.write_text("flags\t: " + " ".join(V3) + "\n\nflags : " +
                    " ".join(V2 - {"pni"}) + " sse3\n")
    monkeypatch.setattr(vm, "Path", lambda _: path)
    assert vm.local_cpu_flags() == V2
    path.write_text("flags : " + " ".join(V3 - {"abm"}) + " lzcnt\n")
    assert vm.local_cpu_flags() == V3
    path.write_text("processor : 0\n")
    assert vm.local_cpu_flags() is None
    path.unlink()
    assert vm.local_cpu_flags() is None


@pytest.mark.parametrize("distro", ["rocky9", "almalinux9", "almalinux10-v2"])
def test_v2_guest_on_older_and_compatible_hosts(monkeypatch, distro):
    cfg = definition(distro)
    monkeypatch.setattr(vm, "local_cpu_flags", lambda: V2 - {"popcnt"})
    with pytest.raises(vm.KVMError, match="requires x86-64-v2.*popcnt.*almalinux8"):
        vm.check_image_cpu(cfg)
    monkeypatch.setattr(vm, "local_cpu_flags", lambda: V2)
    vm.check_image_cpu(cfg)


@pytest.mark.parametrize("distro", ["rocky10", "almalinux10"])
def test_v3_requires_every_feature_even_with_an_older_os_variant(monkeypatch, distro):
    cfg = definition(distro)
    cfg["vm"]["os_variant"] = "almalinux9"
    flags = V3.copy()
    monkeypatch.setattr(vm, "local_cpu_flags", lambda: flags)
    vm.check_image_cpu(cfg)
    for flag in V3:
        flags.remove(flag)
        with pytest.raises(vm.KVMError, match=f"requires x86-64-v3.*{flag}"):
            vm.check_image_cpu(cfg)
        flags.add(flag)


def test_other_images_and_offline_validation_do_not_probe_cpu(monkeypatch):
    monkeypatch.setattr(vm, "local_cpu_flags", lambda: pytest.fail("unexpected CPU probe"))
    definition("rocky10")
    for alias in ("rocky8", "almalinux8", "debian13", "ubuntu24.04"):
        vm.check_image_cpu(definition(alias))
    cfg = definition("almalinux10")
    cfg["storage"]["image"] = {"path": "/images/custom.qcow2"}
    cfg["vm"]["os_variant"] = "almalinux10"
    vm.check_image_cpu(cfg)


@pytest.mark.parametrize("cpu", ["host-passthrough,-avx2", "host-passthrough,disable=avx2",
                                 "host-model,forbid=avx2"])
def test_masked_feature_is_unavailable(monkeypatch, cpu):
    monkeypatch.setattr(vm, "local_cpu_flags", lambda: V3)
    with pytest.raises(vm.KVMError, match="x86-64-v3.*avx2"):
        vm.check_image_cpu(definition("rocky10", cpu))


@pytest.mark.parametrize("model", ["host-model", "SandyBridge"])
def test_virtual_cpu_can_expose_fewer_features_than_host(monkeypatch, model):
    monkeypatch.setattr(vm, "local_cpu_flags", lambda: V3)
    def virsh(cmd, **kwargs):
        assert cmd[:3] == ["virsh", "-c", vm.LIBVIRT_URI]
        assert cmd[cmd.index("--machine") + 1] == "q35"
        features = "".join(f"<feature policy='require' name='{f}'/>"
                           for f in "cx16 lahf_lm popcnt pni sse4.1 sse4.2 ssse3".split())
        if model == "host-model":
            assert "domcapabilities" in cmd and "--expand-cpu-features" in cmd
            xml = f"<domainCapabilities><cpu><mode name='host-model'>{features}</mode></cpu></domainCapabilities>"
        else:
            assert "hypervisor-cpu-baseline" in cmd and "--features" in cmd
            assert cmd[cmd.index("--model") + 1] == model
            xml = f"<cpu><model>{model}</model>{features}</cpu>"
        return subprocess.CompletedProcess(cmd, 0, xml, "")
    monkeypatch.setattr(vm, "run", virsh)
    vm.check_image_cpu(definition("almalinux10-v2", model))
    with pytest.raises(vm.KVMError, match="x86-64-v3.*avx2"):
        vm.check_image_cpu(definition("almalinux10", model))


def test_remote_passthrough_never_uses_controller_cpu(monkeypatch, caplog):
    monkeypatch.setattr(vm, "LIBVIRT_URI", "qemu+ssh://host.example/system")
    monkeypatch.setattr(vm, "Path", lambda _: pytest.fail("unexpected local CPU probe"))
    vm.check_image_cpu(definition("almalinux10"))
    assert "Cannot verify" in caplog.text and "x86-64-v3" in caplog.text


def test_unavailable_model_expansion_warns(monkeypatch, caplog):
    monkeypatch.setattr(vm, "local_cpu_flags", lambda: V3)
    monkeypatch.setattr(vm, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", ""))
    vm.check_image_cpu(definition("rocky9", "host-model"))
    assert "Cannot verify" in caplog.text and "x86-64-v2" in caplog.text
