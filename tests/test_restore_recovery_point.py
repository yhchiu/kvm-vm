"""The documented backup check must succeed before the restore tool runs."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

import restore_recovery_point as restore
from test_backup_check import build_set


@pytest.mark.parametrize("point, missing, accepted", [(None, False, True), (1, False, True),
                                                      (2, True, False), (9, False, False)])
def test_restore_main_checks_the_chain_through_cli(tmp_path, monkeypatch, point, missing, accepted):
    backup = build_set(tmp_path / "backup")
    if missing:
        (backup / "vda.inc.virtnbdbackup.1.data").unlink()
    if point is not None:
        folder = tmp_path / "points" / str(point)
        folder.mkdir(parents=True)
        (folder / "config.json").write_text(json.dumps({}))
    argv = ["restore", "--set", str(tmp_path), "--key", str(tmp_path / "key"),
            "--name", "restore-preflight-test"]
    argv += ["--single"] if point is None else ["--point", str(point)]
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(restore.os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(restore.os, "umask", lambda mode: 0)
    monkeypatch.setenv("LC_ALL", "C")
    # The chain check must not depend on other VMs already present on the host.
    # Refusal of a native inventory is covered by test_legacy_restore_refuses_native_destination.
    isolated_state = tmp_path / "state"
    isolated_provisioning = tmp_path / "provisioning"
    isolated_state.mkdir()
    isolated_provisioning.mkdir()
    monkeypatch.setenv("KVM_VM_PROVISIONING_DIR", str(isolated_provisioning))
    real_paths = restore.managed_restore_paths

    def isolated_paths(name):
        paths = real_paths(name)
        paths["state"] = isolated_state / (name + ".json")
        return paths

    monkeypatch.setattr(restore, "managed_restore_paths", isolated_paths)
    original = subprocess.run
    calls = []

    class RestoreReached(Exception):
        pass

    def external(command, **kwargs):
        calls.append(list(command))
        if command[0] == "sha256sum":
            return subprocess.CompletedProcess(command, 0, "", "")
        if command[0] == "virsh":
            assert command[3] == "domstate"
            return subprocess.CompletedProcess(command, 1, "", "")
        if command[0] == "kvm-vm":
            # Execute the actual parser and command in a separate process.
            script = Path(__file__).resolve().parents[1] / "kvm-vm"
            return original([sys.executable, str(script), *command[1:]], **kwargs)
        assert (isolated_state / ".lifecycle-lock" / "owner").is_file()
        assert command[0] == "virtnbdrestore"
        raise RestoreReached

    monkeypatch.setattr(subprocess, "run", external)
    with pytest.raises(RestoreReached if accepted else subprocess.CalledProcessError):
        restore.main()
    assert not (isolated_state / ".lifecycle-lock").exists()
    check = [c for c in calls if c[0] == "kvm-vm"]
    assert check == [["kvm-vm", "backup", "check", str(backup)] +
                     ([] if point is None else ["--until", f"virtnbdbackup.{point}"])]
    assert any(c[0] == "virtnbdrestore" for c in calls) == accepted


def test_native_set_without_legacy_config_refuses_before_restore(tmp_path, monkeypatch):
    management = tmp_path / "points" / "1" / "management"
    management.mkdir(parents=True)
    (management / "management.json").write_text("{}\n", encoding="utf-8")
    (management / "provisioning.yaml").write_text("version: 2\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["restore", "--set", str(tmp_path), "--key", str(tmp_path / "key"),
                                      "--name", "restore-preflight-test", "--point", "1"])
    monkeypatch.setattr(restore.os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(restore.os, "umask", lambda mode: 0)
    calls = []

    def external(command, **kwargs):
        calls.append(list(command))
        if command[0] == "sha256sum":
            return subprocess.CompletedProcess(command, 0, "", "")
        raise AssertionError(command)

    monkeypatch.setattr(subprocess, "run", external)
    with pytest.raises(RuntimeError, match="not enabled by default"):
        restore.main()
    assert [call[0] for call in calls] == ["sha256sum"]


def test_legacy_point_missing_config_refuses_clearly(tmp_path, monkeypatch):
    (tmp_path / "points" / "1" / "management").mkdir(parents=True)
    monkeypatch.setattr(sys, "argv", ["restore", "--set", str(tmp_path), "--key", str(tmp_path / "key"),
                                      "--name", "restore-preflight-test", "--point", "1"])
    monkeypatch.setattr(restore.os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(restore.os, "umask", lambda mode: 0)

    def external(command, **kwargs):
        if command[0] == "sha256sum":
            return subprocess.CompletedProcess(command, 0, "", "")
        raise AssertionError(command)

    monkeypatch.setattr(subprocess, "run", external)
    with pytest.raises(RuntimeError, match="missing config.json"):
        restore.main()


def test_restore_destination_checks_uuid_mac_and_local_static_ip(tmp_path, monkeypatch):
    mgmt = tmp_path / "management"
    mgmt.mkdir()
    def_dir = tmp_path / "definitions"
    def_dir.mkdir()

    (mgmt / "domain.xml").write_text(
        "<domain><name>web01</name><uuid>11111111-1111-1111-1111-111111111111</uuid>"
        "<devices><interface type='bridge'><mac address='52:54:00:aa:bb:01'/><source bridge='br0'/></interface></devices></domain>",
        encoding="utf-8",
    )
    (mgmt / "effective.yaml").write_text(
        "version: 1\nvm:\n  name: web01\nnetwork:\n  mode: bridge\n  bridge: br0\n  ipv4:\n    method: static\n    address: 192.0.2.50/24\n    gateway: 192.0.2.1\n",
        encoding="utf-8",
    )
    (def_dir / "other01.yaml").write_text(
        "version: 1\nvm:\n  name: other01\nnetwork:\n  mode: bridge\n  bridge: br0\n  ipv4:\n    method: static\n    address: 192.0.2.50/24\n    gateway: 192.0.2.1\n",
        encoding="utf-8",
    )

    state = {"uuids": "", "mac": "52:54:00:aa:bb:99", "host_ips": []}

    def fake_run(*args, check=True, capture=True):
        if args[:2] == ("ip", "-j"):
            return json.dumps(state["host_ips"])
        if args[0] == "virsh":
            sub = args[3]
            if sub == "list" and "--name" in args:
                return "other01\n"
            if sub == "list" and "--uuid" in args:
                return state["uuids"]
            if sub == "domiflist":
                return f"vnet0 bridge br0 virtio {state['mac']}\n"
        return ""

    monkeypatch.setattr(restore, "run", fake_run)
    monkeypatch.setattr(restore.shutil, "which", lambda cmd: f"/usr/bin/{cmd}")

    # UUID conflict
    state["uuids"] = "11111111-1111-1111-1111-111111111111\n"
    with pytest.raises(RuntimeError, match="Destination UUID conflict"):
        restore.check_destination_conflicts("web01", mgmt, def_dir)
    state["uuids"] = ""

    # MAC conflict
    state["mac"] = "52:54:00:aa:bb:01"
    with pytest.raises(RuntimeError, match="Destination MAC conflict"):
        restore.check_destination_conflicts("web01", mgmt, def_dir)
    state["mac"] = "52:54:00:aa:bb:99"

    # Static IP conflict with destination VM definition -> blocked by default, allowed with allow_ip_conflict
    with pytest.raises(RuntimeError, match=r"(?s)Destination static IP conflict.*other01"):
        restore.check_destination_conflicts("web01", mgmt, def_dir)
    allowed = restore.check_destination_conflicts("web01", mgmt, def_dir, allow_ip_conflict=True)
    assert len(allowed) == 1



def test_legacy_restore_refuses_native_management_before_hypervisor(tmp_path, monkeypatch):
    management = tmp_path / 'management'; management.mkdir()
    (management / 'provisioning.yaml').write_text('version: 1\n')
    monkeypatch.setattr(sys, 'argv', ['restore', '--set', str(tmp_path), '--key', str(tmp_path / 'key'),
                                     '--name', 'web01', '--single'])
    monkeypatch.setattr(restore.os, 'geteuid', lambda: 0)
    monkeypatch.setattr(restore.os, 'umask', lambda mode: 0)
    calls = []
    def external(command, **kwargs):
        calls.append(command)
        assert command[0] == 'sha256sum'
        return subprocess.CompletedProcess(command, 0, '', '')
    monkeypatch.setattr(subprocess, 'run', external)
    with pytest.raises(RuntimeError, match='Native management restore is not enabled'):
        restore.main()
    assert len(calls) == 1


def test_restore_name_cannot_escape_managed_directories():
    with pytest.raises(RuntimeError, match="Invalid restore name"):
        restore.require_restore_name("../../../../tmp/escaped")
    with pytest.raises(RuntimeError, match="Invalid restore name"):
        restore.require_restore_name("web';touch /tmp/pwned")


def test_retarget_rewrites_only_the_matching_system_disk_and_seed():
    xml = """<domain><name>web</name>
      <os><type arch='x86_64' machine='pc-q35-7.2'>hvm</type></os>
      <devices>
        <emulator>/usr/bin/qemu-system-x86_64</emulator>
        <disk type='file' device='disk'><source file='/var/lib/libvirt/images/vm/web.qcow2'/></disk>
        <disk type='file' device='disk'><source file='/var/lib/libvirt/images/data.qcow2'/></disk>
        <disk type='file' device='cdrom'><source file='/var/lib/libvirt/images/cloud-init/web/seed.img'/></disk>
      </devices></domain>"""
    disk = restore.Path("/var/lib/libvirt/images/vm/web.qcow2")
    seed = restore.Path("/var/lib/libvirt/images/cloud-init/web/seed.img")
    rendered = restore.retarget_domain_xml(
        xml, name="web", disk=disk, seed=seed, machine="pc-q35-8.0", emulator="/usr/bin/qemu-system-x86_64",
        old_disk="/var/lib/libvirt/images/vm/web.qcow2",
        old_seed="/var/lib/libvirt/images/cloud-init/web/seed.img",
    )
    root = restore.ET.fromstring(rendered)
    files = [item.get("file") for item in root.findall("./devices/disk/source")]
    assert files == [str(disk), "/var/lib/libvirt/images/data.qcow2", str(seed)]
    assert root.find("./os/type").get("machine") == "pc-q35-8.0"
    with pytest.raises(RuntimeError, match="exactly one system disk"):
        restore.retarget_domain_xml(
            xml, name="web", disk=disk, seed=seed, machine="q35", emulator="/usr/bin/qemu-system-x86_64",
            old_disk="/var/lib/libvirt/images/",
            old_seed="/var/lib/libvirt/images/cloud-init/web/seed.img",
        )


def test_legacy_restore_refuses_native_destination(tmp_path):
    state = tmp_path / "state"
    provisioning = tmp_path / "provisioning"
    state.mkdir()
    provisioning.mkdir()
    restore.require_legacy_only_destination(state, provisioning)
    (state / "native.json").write_text('{"version": 2}')
    with pytest.raises(RuntimeError, match="legacy-only"):
        restore.require_legacy_only_destination(state, provisioning)
    (state / "native.json").write_text('{"version": 1}')
    (provisioning / "native.yaml").write_text("version: 1\n")
    with pytest.raises(RuntimeError, match="legacy-only"):
        restore.require_legacy_only_destination(state, provisioning)


def test_define_drops_only_a_watchdog_the_destination_rejects(tmp_path, monkeypatch, capsys):
    path = tmp_path / "domain.xml"
    path.write_text("<domain><name>web</name><devices>"
                    "<watchdog model='itco' action='reset'/>"
                    "<emulator>/usr/bin/qemu-system-x86_64</emulator></devices></domain>")
    calls = []

    def fake_virsh(*args, check=True):
        calls.append(args)
        if len(calls) == 1:
            raise subprocess.CalledProcessError(
                1, args, stderr="error: unsupported configuration: unknown watchdog model 'itco'\n")
        return ""

    monkeypatch.setattr(restore, "virsh", fake_virsh)
    restore.define_restored_domain(path)
    assert "watchdog" not in path.read_text()
    assert "emulator" in path.read_text()
    assert len(calls) == 2
    assert "itco" in capsys.readouterr().out

    path.write_text("<domain><devices><watchdog model='itco'/></devices></domain>")

    def other_error(*args, check=True):
        raise subprocess.CalledProcessError(1, args, stderr="error: something else\n")

    monkeypatch.setattr(restore, "virsh", other_error)
    with pytest.raises(subprocess.CalledProcessError):
        restore.define_restored_domain(path)
    assert "watchdog" in path.read_text()

def test_restore_leaves_another_writers_lock_intact(tmp_path):
    lock = tmp_path / ".lifecycle-lock"
    lock.mkdir()
    (lock / "owner").write_text("existing writer")
    with pytest.raises(RuntimeError, match="Lifecycle lock already exists"):
        with restore.legacy_restore_lock(tmp_path):
            pytest.fail("concurrent writer acquired the lock")
    assert (lock / "owner").read_text() == "existing writer"
