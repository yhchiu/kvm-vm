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
        assert command[0] == "virtnbdrestore"
        raise RestoreReached

    monkeypatch.setattr(subprocess, "run", external)
    with pytest.raises(RestoreReached if accepted else subprocess.CalledProcessError):
        restore.main()
    check = [c for c in calls if c[0] == "kvm-vm"]
    assert check == [["kvm-vm", "backup", "check", str(backup)] +
                     ([] if point is None else ["--until", f"virtnbdbackup.{point}"])]
    assert any(c[0] == "virtnbdrestore" for c in calls) == accepted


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
