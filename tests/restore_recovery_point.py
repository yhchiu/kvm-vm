#!/usr/bin/env python3
"""Restore one recovery point of a retained Backup set on a destination host.

Run as root on the replacement KVM host with kvm-vm installed and the sealed set
already transferred. The script follows docs/full-backup-restore.md: verify the
set, reconstruct the chosen point, pair it with that point's management
artifacts, map host-specific paths, define and boot the guest, then check data,
identity, persistent configuration and kvm-vm management. It never reads the
source host. It leaves the restored guest running so the operator can continue.

Supported sets: either a full-only set written by tests/prepare_full_backup.py
(use --single) or a point-based set written by tests/prepare_incremental_backup.py.
"""

import argparse
from contextlib import contextmanager
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET

import yaml

KEY_OPTIONS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
               "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
               "-o", "LogLevel=ERROR"]
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")


def require_restore_name(name):
    """A restore name is one path component, never a relative path."""
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise RuntimeError("Invalid restore name")
    return name


def managed_restore_paths(name):
    name = require_restore_name(name)
    disk_dir = Path("/var/lib/libvirt/images/vm")
    cloud_root = Path("/var/lib/libvirt/images/cloud-init")
    definition_dir = Path("/etc/kvm-vm/definitions")
    state_dir = Path("/var/lib/kvm-vm/state")
    paths = {
        "disk": disk_dir / (name + ".qcow2"),
        "cloud": cloud_root / name,
        "definition": definition_dir / (name + ".yaml"),
        "state": state_dir / (name + ".json"),
    }
    for path, root in (
        (paths["disk"], disk_dir),
        (paths["cloud"], cloud_root),
        (paths["definition"], definition_dir),
        (paths["state"], state_dir),
    ):
        if ".." in path.parts:
            raise RuntimeError("Restore path escapes its managed directory: " + str(path))
        try:
            path.relative_to(root)
        except ValueError as exc:
            raise RuntimeError("Restore path escapes its managed directory: " + str(path)) from exc
    return paths


def retarget_domain_xml(xml_text, *, name, disk, seed, machine, emulator, old_disk, old_seed):
    """Rewrite only the system disk, seed, machine type and emulator.

    String replacement would also change a data disk when the old disk value
    is a prefix of that path, and a name containing a quote could leave the
    file attribute.
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise RuntimeError("Backup domain XML is not well formed") from exc
    if root.findtext("name") != name:
        raise RuntimeError("Restore name does not match the backup domain name")
    system = [item for item in root.findall("./devices/disk[@device='disk']")
              if item.find("source") is not None and item.find("source").get("file") == old_disk]
    if len(system) != 1:
        raise RuntimeError("Backup XML does not contain exactly one system disk path")
    system[0].find("source").set("file", str(disk))
    seeds = [item for item in root.findall("./devices/disk[@device='cdrom']")
             if item.find("source") is not None and item.find("source").get("file") == old_seed]
    if len(seeds) != 1:
        raise RuntimeError("Backup XML does not contain exactly one seed path")
    seeds[0].find("source").set("file", str(seed))
    os_type = root.find("./os/type")
    emulator_node = root.find("./devices/emulator")
    if os_type is None or emulator_node is None:
        raise RuntimeError("Backup XML is missing its machine type or emulator")
    os_type.set("machine", machine)
    emulator_node.text = emulator
    rendered = ET.tostring(root, encoding="unicode")
    if old_disk != str(disk) and old_disk in rendered:
        raise RuntimeError("Source disk path remains in the domain XML: " + old_disk)
    if old_seed != str(seed) and old_seed in rendered:
        raise RuntimeError("Source seed path remains in the domain XML: " + old_seed)
    return rendered


def without_watchdogs(xml_text):
    """Return XML without watchdog devices, and the models that were removed.

    Libvirt 11 can add an itco watchdog that libvirt 9 refuses to define.
    The caller decides whether the destination actually rejected it.
    """
    root = ET.fromstring(xml_text)
    devices = root.find("devices")
    removed = []
    if devices is not None:
        for item in list(devices.findall("watchdog")):
            removed.append(item.get("model") or "")
            devices.remove(item)
    return ET.tostring(root, encoding="unicode"), removed


def define_restored_domain(xml_path):
    """Define a restored domain, dropping a watchdog the destination cannot name."""
    try:
        virsh("define", str(xml_path))
        return
    except subprocess.CalledProcessError as exc:
        detail = ((exc.stderr or "") + "\n" + (exc.stdout or "")).lower()
        if "unknown watchdog model" not in detail:
            raise
    rewritten, removed = without_watchdogs(xml_path.read_text(encoding="utf-8"))
    if not removed:
        raise RuntimeError("Destination rejected a watchdog, but the domain XML has none")
    xml_path.write_text(rewritten, encoding="utf-8")
    print("WARNING: destination libvirt rejected watchdog model %s; defining without it"
          % ",".join(removed), flush=True)
    virsh("define", str(xml_path))


def run(*args, check=True, capture=True):
    return subprocess.run(args, check=check, text=True,
                          capture_output=capture).stdout if capture else subprocess.run(args, check=check)


def virsh(*args, check=True):
    return run("virsh", "-c", "qemu:///system", *args, check=check)


def host_machine_and_emulator():
    """Return the destination's q35 machine type and QEMU binary from libvirt."""
    caps = ET.fromstring(virsh("capabilities"))
    for guest in caps.findall("guest"):
        arch = guest.find("arch")
        if guest.findtext("os_type") != "hvm" or arch is None or arch.get("name") != "x86_64":
            continue
        emulator = arch.findtext("emulator")
        for machine in arch.findall("machine"):
            if machine.text == "q35":
                return machine.get("canonical"), emulator
    raise RuntimeError("Destination does not offer a q35 machine type")


def ssh(ip, key, command):
    return run("ssh", "-i", str(key), *KEY_OPTIONS, "admin@" + ip, command)


def wait_for_ssh(name, key, timeout=240):
    deadline = time.monotonic() + timeout
    ip = None
    while time.monotonic() < deadline:
        out = virsh("domifaddr", name, "--source", "lease", check=False)
        found = re.findall(r"ipv4\s+(\d+\.\d+\.\d+\.\d+)/", out)
        if found:
            ip = found[0]
            try:
                ssh(ip, key, "true")
                return ip
            except subprocess.CalledProcessError:
                pass
        time.sleep(3)
    raise RuntimeError("Guest SSH did not become reachable (last IP %s)" % ip)


def _attachment_key(net):
    if not isinstance(net, dict):
        return None
    mode = str(net.get("mode", "bridge")).lower()
    if mode == "bridge":
        return ("bridge", str(net.get("bridge") or "br0"))
    if mode == "macvtap":
        return ("macvtap", str(net["parent"])) if net.get("parent") else None
    if mode == "nat":
        return ("nat", str(net.get("libvirt_network") or "default"))
    return None


def _static_ips(net):
    ips = []
    if not isinstance(net, dict):
        return ips
    for key in ("ipv4", "ipv6"):
        sec = net.get(key)
        if not isinstance(sec, dict) or str(sec.get("method", "")).lower() != "static" or not sec.get("address"):
            continue
        try:
            ips.append(ipaddress.ip_interface(str(sec["address"])).ip)
        except ValueError:
            continue
    return ips


def check_destination_conflicts(name, management, definition_dir, *, allow_ip_conflict=False):
    """Fail fast on destination UUID, MAC, or local static IP conflicts."""
    domain_xml_path = management / "domain.xml"
    effective_yaml_path = management / "effective.yaml"
    if not domain_xml_path.is_file() and not effective_yaml_path.is_file():
        return []

    existing_domains = {
        ln.strip() for ln in virsh("list", "--all", "--name", check=False).splitlines() if ln.strip()
    }

    if domain_xml_path.is_file():
        root = ET.fromstring(domain_xml_path.read_text(encoding="utf-8"))
        target_uuid = (root.findtext("uuid") or "").strip().lower()
        if target_uuid:
            existing_uuids = {
                ln.strip().lower() for ln in virsh("list", "--all", "--uuid", check=False).splitlines() if ln.strip()
            }
            if target_uuid in existing_uuids:
                raise RuntimeError("Destination UUID conflict: " + target_uuid)

        target_macs = {
            el.attrib["address"].strip().lower()
            for el in root.findall("./devices/interface/mac")
            if el.attrib.get("address")
        }
        if target_macs:
            for other in sorted(existing_domains):
                if other == name:
                    continue
                for line in virsh("domiflist", other, check=False).splitlines():
                    cols = line.split()
                    if len(cols) >= 5 and cols[-1].lower() in target_macs:
                        raise RuntimeError(f"Destination MAC conflict ({cols[-1].lower()}) with existing VM '{other}'")

    ip_conflicts = []
    if effective_yaml_path.is_file():
        cfg = yaml.safe_load(effective_yaml_path.read_text(encoding="utf-8")) or {}
        net = cfg.get("network") if isinstance(cfg, dict) else None
        target_ips = set(_static_ips(net))
        target_attach = _attachment_key(net)
        if target_ips:
            if shutil.which("ip"):
                out = run("ip", "-j", "addr", "show", check=False)
                if out.strip():
                    try:
                        entries = json.loads(out)
                    except json.JSONDecodeError:
                        entries = []
                    for entry in entries:
                        ifname = str(entry.get("ifname", ""))
                        for ai in entry.get("addr_info", []):
                            if not ai.get("local"):
                                continue
                            try:
                                addr = ipaddress.ip_address(str(ai["local"]))
                            except ValueError:
                                continue
                            if not (addr.is_loopback or addr.is_link_local) and addr in target_ips:
                                ip_conflicts.append(f"Static IP {addr} conflicts with destination host interface '{ifname}'")

            if definition_dir.is_dir():
                for path in sorted(definition_dir.glob("*.yaml")):
                    if path.is_symlink() or not path.is_file():
                        continue
                    try:
                        other_cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                    except (OSError, yaml.YAMLError):
                        continue
                    other_name = (other_cfg.get("vm") or {}).get("name") or path.stem
                    if other_name == name or other_name not in existing_domains:
                        continue
                    other_net = other_cfg.get("network")
                    if target_attach and _attachment_key(other_net) != target_attach:
                        continue
                    for other_ip in _static_ips(other_net):
                        if other_ip in target_ips:
                            ip_conflicts.append(
                                f"Static IP {other_ip} conflicts with destination VM '{other_name}' ({path})"
                            )

    if ip_conflicts:
        if allow_ip_conflict:
            for item in ip_conflicts:
                print("WARNING (allowing IP conflict with --no-start):", item, flush=True)
            return ip_conflicts
        raise RuntimeError(
            "Destination static IP conflict:\n  - " + "\n  - ".join(ip_conflicts)
            + "\nUse --no-start --allow-ip-conflict if pre-staging a replacement VM."
        )
    return []


@contextmanager
def legacy_restore_lock(state_dir):
    """Serialize the standalone v1 restore writer with core and companion CLIs."""
    state_dir.mkdir(parents=True, exist_ok=True)
    lock = state_dir / ".lifecycle-lock"
    try:
        lock.mkdir()
    except FileExistsError as exc:
        raise RuntimeError(f"Lifecycle lock already exists: {lock}") from exc
    try:
        (lock / "owner").write_text(f"pid={os.getpid()} command=legacy-restore\n")
        yield
    finally:
        (lock / "owner").unlink(missing_ok=True)
        lock.rmdir()


def require_legacy_only_destination(state_dir, provisioning_dir):
    """The legacy acceptance writer does not implement mixed native inventory."""
    operations = state_dir / ".ip-operations"
    if operations.is_symlink() or (operations.exists() and
            (not operations.is_dir() or any(operations.glob("*.json")))):
        raise RuntimeError("Pending IP operation; recover before legacy restore")
    if any(provisioning_dir.glob("*.yaml")):
        raise RuntimeError("Legacy restore requires a legacy-only destination; native provisioning exists")
    for path in state_dir.glob("*.json"):
        if path.is_symlink() or not path.is_file():
            raise RuntimeError("Cannot establish legacy-only destination: " + str(path))
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError) as exc:
            raise RuntimeError("Cannot read destination state: " + str(path)) from exc
        if not isinstance(record, dict) or record.get("version", 1) != 1:
            raise RuntimeError("Legacy restore requires a legacy-only destination: " + str(path))


def load_point_config(path):
    """Read one legacy recovery-point description. A symlink is not a config file."""
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("Legacy recovery point is missing config.json")
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError("Legacy recovery point config.json is unreadable") from exc
    if not isinstance(config, dict):
        raise RuntimeError("Legacy recovery point config.json is unreadable")
    return config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", required=True, type=Path, help="Transferred recovery-set directory")
    parser.add_argument("--key", required=True, type=Path, help="Dedicated guest private key (not in the set)")
    parser.add_argument("--name", required=True, help="Exact domain name recorded in the set")
    parser.add_argument("--point", type=int, help="Recovery point number (point-based sets)")
    parser.add_argument("--single", action="store_true", help="Full-only set with a top-level management directory")
    parser.add_argument("--native", action="store_true", help="Use the gated v3 native restore writer")
    parser.add_argument("--no-start", action="store_true", help="Define the restored VM without starting it")
    parser.add_argument("--allow-ip-conflict", action="store_true",
                        help="Allow local static IP conflict when pre-staging (requires --no-start)")
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise RuntimeError("Run as root on the replacement host")
    if args.single == (args.point is not None):
        raise RuntimeError("Choose either --single or --point N")
    if args.allow_ip_conflict and not args.no_start:
        raise RuntimeError("--allow-ip-conflict requires --no-start so the restored VM does not boot with a duplicate IP")
    os.environ["LC_ALL"] = "C"
    os.umask(0o077)
    recovery, name = args.set, require_restore_name(args.name)
    sums = subprocess.run(["sha256sum", "-c", "--quiet", "SHA256SUMS"], cwd=recovery, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if sums.returncode != 0:
        raise RuntimeError("Refusing to restore: the sealed set does not match SHA256SUMS; "
                           "re-copy it from retained storage:\n" + sums.stdout.strip())
    print("SET CHECKSUMS OK", flush=True)
    if args.single:
        management, expected_file, until = recovery / "management", recovery / "management" / "guest-expected.txt", []
        config = None
        config_path = None
    else:
        point_dir = recovery / "points" / str(args.point)
        management, expected_file = point_dir / "management", point_dir / "guest-expected.txt"
        until = ["--until", "virtnbdbackup.%d" % args.point]
        config_path = point_dir / "config.json"
        config = None
    backup = recovery / "backup"
    native_artifacts = (management / "management.json", management / "provisioning.yaml")
    is_native = any(path.exists() or path.is_symlink() for path in native_artifacts)
    if is_native:
        if not args.native:
            raise RuntimeError("Native management restore is not enabled by default; use --native after v3 cutover")
        if config_path is not None and config_path.is_file() and not config_path.is_symlink():
            config = load_point_config(config_path)
        machine, emulator = host_machine_and_emulator()
        command = ["kvm-vm", "backup", "restore-native", name, str(recovery), "--machine", machine,
                   "--emulator", emulator, "--yes"]
        command += ["--single"] if args.single else ["--point", str(args.point)]
        if args.allow_ip_conflict:
            command.append("--allow-ip-conflict")
        start = time.monotonic()
        # The CLI owns the lock, validates the full set, and leaves it shut off.
        run(*command, capture=False)
        restore_seconds = time.monotonic() - start
        defined = ET.fromstring(virsh("dumpxml", "--inactive", name))
        return verify_restored_guest(args, management, expected_file, config, defined, restore_seconds, native=True)
    if args.native:
        raise RuntimeError("Legacy recovery set: restore as v1 and migrate separately")
    if config_path is not None:
        config = load_point_config(config_path)
    paths = managed_restore_paths(name)
    with legacy_restore_lock(paths["state"].parent):
        return restore_legacy(args, paths, management, expected_file, config, until)


def restore_legacy(args, paths, management, expected_file, config, until):
    name, recovery = args.name, args.set
    backup = recovery / "backup"
    if virsh("domstate", name, check=False).strip() or paths["state"].exists():
        raise RuntimeError("Name conflict on destination: " + name)
    disk, cloud_dir = paths["disk"], paths["cloud"]
    disk_dir, definition_dir, state_dir = disk.parent, paths["definition"].parent, paths["state"].parent
    require_legacy_only_destination(state_dir, Path(os.environ.get("KVM_VM_PROVISIONING_DIR", "/etc/kvm-vm/provisioning")))
    restored = Path("/var/lib/libvirt/images") / ("restored-" + name)
    if ".." in restored.parts or restored.parent != Path("/var/lib/libvirt/images"):
        raise RuntimeError("Restore work directory escapes /var/lib/libvirt/images")
    for path in (disk, cloud_dir, restored, paths["definition"]):
        if path.exists():
            raise RuntimeError("Destination path conflict: " + str(path))
    check_destination_conflicts(name, management, definition_dir, allow_ip_conflict=args.allow_ip_conflict)
    # virtnbdrestore exits 0 for a missing increment or an unknown --until, so refuse first.
    run("kvm-vm", "backup", "check", str(backup), *until, capture=False)
    start = time.monotonic()
    run("virtnbdrestore", "-i", str(backup), "-o", "verify", capture=False)
    run("virtnbdrestore", "-i", str(backup), "-o", str(restored), *until, capture=False)
    restore_seconds = time.monotonic() - start
    files = sorted(restored.glob("*.qcow2"))
    if len(files) != 1:
        raise RuntimeError("Expected exactly one restored disk: %r" % files)
    info = json.loads(run("qemu-img", "info", "--output=json", str(files[0])))
    if info.get("format") != "qcow2" or "backing-filename" in info:
        raise RuntimeError("Restored disk is not a standalone qcow2")
    run("qemu-img", "check", str(files[0]))
    # umask 077 would leave these directories untraversable by the QEMU user.
    disk_dir.mkdir(parents=True, exist_ok=True)
    disk_dir.chmod(0o755)
    shutil.move(str(files[0]), str(disk))
    cloud_dir.parent.mkdir(parents=True, exist_ok=True)
    cloud_dir.parent.chmod(0o755)
    shutil.copytree(management / "cloud", cloud_dir, copy_function=shutil.copy2)
    cloud_dir.chmod(0o755)
    state = json.loads((management / "state.json").read_text())
    old_disk, old_cloud, old_seed = state["disk"], state["cloud_dir"], state["seed"]
    state.update(definition=str(paths["definition"]), disk=str(disk),
                 cloud_dir=str(cloud_dir), seed=str(cloud_dir / "seed.img"))
    definition_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(management / "effective.yaml", paths["definition"])
    paths["state"].write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    machine, emulator = host_machine_and_emulator()
    xml = retarget_domain_xml(
        (management / "domain.xml").read_text(),
        name=name, disk=disk, seed=cloud_dir / "seed.img", machine=machine, emulator=emulator,
        old_disk=old_disk, old_seed=old_seed,
    )
    for leftover, current in ((old_disk, disk), (old_cloud, cloud_dir)):
        if leftover != str(current) and leftover in xml:
            raise RuntimeError("Source path remains in the domain XML: " + leftover)
    work = recovery.parent / ("work-%s-%s" % (name, "single" if args.single else args.point))
    work.mkdir(exist_ok=True)
    (work / "domain.xml").write_text(xml, encoding="utf-8")
    define_restored_domain(work / "domain.xml")
    defined = ET.fromstring(virsh("dumpxml", "--inactive", name))
    return verify_restored_guest(args, management, expected_file, config, defined, restore_seconds, native=False)


def verify_restored_guest(args, management, expected_file, config, defined, restore_seconds, *, native):
    name, recovery = args.name, args.set
    if config is not None:
        assert int(defined.findtext("vcpu")) == config["vcpus"], "vCPU configuration of the chosen point"
        assert int(defined.findtext("memory")) // 1024 == config["memory_mib"], "memory of the chosen point"
    if args.no_start:
        print("RESTORE DEFINED (domain left shut off due to --no-start): " + name, flush=True)
        return
    boot = time.monotonic()
    virsh("start", name)
    ip = wait_for_ssh(name, args.key)
    ssh(ip, args.key, "sudo cloud-init status --wait")
    print("BOOT TO SSH %.1f s; RESTORE %.1f s" % (time.monotonic() - boot, restore_seconds), flush=True)
    command_file = (recovery / "management" if args.single else recovery) / "guest-identity-command.txt"
    command = command_file.read_text().strip()
    expected = expected_file.read_text().strip()
    actual = ssh(ip, args.key, command).strip()
    if actual != expected:
        raise AssertionError("Guest data or identity differs from the chosen point.\nexpected:\n%s\nactual:\n%s"
                             % (expected, actual))
    if config is not None:
        cpus = int(ssh(ip, args.key, "nproc").strip())
        assert cpus == config["vcpus"], "guest CPUs %d != %d" % (cpus, config["vcpus"])
    uuid_expected = ET.fromstring((management / "domain.xml").read_text()).findtext("uuid")
    assert defined.findtext("uuid") == uuid_expected
    print("CHOSEN-POINT DATA, IDENTITY AND CONFIGURATION MATCH", flush=True)
    run("kvm-vm", "status", name, capture=False)
    listing = run("kvm-vm", "list", "--managed")
    assert re.search(r"^%s\s+running\s+yes" % re.escape(name), listing, re.M), listing
    if not native:
        run("kvm-vm", "validate", str(Path("/etc/kvm-vm/definitions") / (name + ".yaml")))
    print("RESTORE PASSED (domain left running): " + name, flush=True)


if __name__ == "__main__":
    main()
