"""Phase 8.5: sealed restore, OS change and shared lifecycle lock, offline only."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import pytest

from test_native_migration import host, vm, UUID, MAC  # noqa: F401
from test_native_lifecycle import native  # noqa: F401
from test_native_companions import nat, forward
from test_backup_check import build_set, set_time


def seal(directory):
    sums = directory / 'SHA256SUMS'
    sums.write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest() + '  ' + p.relative_to(directory).as_posix() + '\n'
                            for p in sorted(directory.rglob('*')) if p.is_file() and p != sums))


@pytest.fixture
def restore_host(host, tmp_path, monkeypatch):
    cfg, legacy, root, definition, state_path = host
    root.set('type', 'kvm')
    os = ET.SubElement(root, 'os')
    ET.SubElement(os, 'type', {'arch': 'x86_64', 'machine': 'pc-q35-9.2'}).text = 'hvm'
    devices = root.find('devices')
    ET.SubElement(devices, 'emulator').text = '/usr/bin/qemu-system-x86_64'
    devices.remove(devices.findall('interface')[0])
    ET.SubElement(devices.find('disk'), 'driver', {'type': 'qcow2'})
    disk = Path(legacy['disk']); cloud = Path(legacy['cloud_dir'])
    state = vm.project_native_state('web', legacy, cfg, root)
    policy = vm.project_provisioning(cfg, definition.parent)
    recovery = tmp_path / 'set'; recovery.mkdir()
    management = recovery / 'management'; management.mkdir()
    (management / 'domain.xml').write_bytes(ET.tostring(root))
    (management / 'state.json').write_bytes(vm.native_state_bytes(state))
    (management / 'provisioning.yaml').write_bytes(vm.native_policy_bytes(policy))
    shutil.copytree(cloud, management / 'cloud')
    vm.seal_native_management(management, 'web', UUID)
    backup = build_set(recovery / 'backup', points=1)
    config = backup / 'vmconfig.virtnbdbackup.0.xml'
    config.write_bytes(ET.tostring(root)); set_time(config, 0)
    seal(recovery)
    disk.unlink(); shutil.rmtree(cloud); state_path.unlink(); definition.unlink()
    m = SimpleNamespace(recovery=recovery, management=management, backup=backup, config=config,
                        root=root, disk=disk, cloud=cloud, state_path=state_path, policy=policy,
                        cmds=[], defined=None, fail=None, other={})
    m.args = argparse.Namespace(name='web', directory=str(recovery), point=None, machine='pc-q35-10.1',
                               emulator='/usr/libexec/qemu-kvm', yes=True, dry_run=False, allow_ip_conflict=False)
    monkeypatch.setattr(vm, 'NATIVE_CUTOVER_ENABLED', True)
    monkeypatch.setattr(vm, 'BASE_DIR', tmp_path / 'base')
    monkeypatch.setattr(vm, 'validate_network_attachment', lambda net: None)
    monkeypatch.setattr(vm, 'check_local_ip_conflicts', lambda *a, **kw: [])
    monkeypatch.setattr(vm, 'restore_selinux', lambda paths: None)
    monkeypatch.setattr(vm, 'output', lambda cmd: '\n'.join(m.other))
    def read_domain(name, **kwargs):
        if name in m.other:
            return m.other[name]
        assert name == 'web' and m.defined is not None
        return m.defined
    monkeypatch.setattr(vm, 'read_domain_config', read_domain)
    monkeypatch.setattr(vm, 'domain_state', lambda name: 'shut off')
    monkeypatch.setattr(vm, 'dominfo_map', lambda name: {'Autostart': 'disable'})
    monkeypatch.setattr(vm, 'qemu_img_info', lambda path, **kw: {'format': 'qcow2', 'virtual-size': 1024**3})
    def run(cmd, **kw):
        m.cmds.append(cmd)
        if cmd[0] == 'virtnbdrestore':
            output = cmd[cmd.index('-o')+1]
            if output != 'verify':
                if m.fail == 'reconstruct':
                    raise vm.KVMError('injected reconstruction failure')
                out = Path(output); out.mkdir()
                (out / 'vda.qcow2').write_bytes(b'restored guest')
        elif cmd[:2] == ['qemu-img', 'check']:
            assert Path(cmd[2]).read_bytes() == b'restored guest'
        elif cmd[3] == 'define':
            if m.fail == 'define':
                raise vm.KVMError('injected define failure')
            m.defined = ET.parse(cmd[4]).getroot()
        elif cmd[3] == 'autostart':
            assert cmd[4:] == [UUID, '--disable']
        else:
            raise AssertionError(cmd)
        return subprocess.CompletedProcess(cmd, 0, '', '')
    monkeypatch.setattr(vm, 'run', run)
    return m


def test_native_restore_publication_and_identity(restore_host):
    m = restore_host
    assert vm.cmd_backup_restore_native(m.args) == 0
    assert m.disk.read_bytes() == b'restored guest'
    assert vm.load_state('web')['uuid'] == UUID
    assert vm.read_provisioning('web') == m.policy
    assert m.defined.findtext('uuid') == UUID
    assert m.defined.find('./os/type').get('machine') == 'pc-q35-10.1'
    assert m.defined.find('./devices/disk/source').get('file') == str(m.disk)
    assert m.defined.find('./devices/disk[@device="cdrom"]/source').get('file') == str(m.cloud / 'seed.img')
    assert not (vm.DEF_DIR / 'web.yaml').exists()
    assert not list(vm.VM_DIR.glob('.web-native-restore-*'))
    assert not list(vm.CLOUD_DIR.glob('.web-native-restore-cloud-*'))
    assert not any(c[0] == 'virsh' and c[3] == 'start' for c in m.cmds)


@pytest.mark.parametrize('boundary', ['gate', 'checksum', 'unsealed', 'wrong-uuid', 'wrong-target', 'name', 'uuid', 'mac', 'path', 'stale-stage'])
def test_native_restore_rejects_before_writing(restore_host, monkeypatch, boundary):
    m = restore_host
    if boundary == 'gate': monkeypatch.setattr(vm, 'NATIVE_CUTOVER_ENABLED', False)
    elif boundary == 'checksum': (m.backup / 'vda.full.data').write_bytes(b'bad')
    elif boundary == 'unsealed': (m.recovery / 'extra').write_text('not sealed')
    elif boundary in {'wrong-uuid', 'wrong-target'}:
        xml = ET.parse(m.config).getroot()
        if boundary == 'wrong-uuid': xml.find('uuid').text = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
        else: xml.find('./devices/disk/target').set('dev', 'vdb')
        xml_path = m.config; xml_path.write_bytes(ET.tostring(xml)); seal(m.recovery)
    elif boundary == 'name': m.other['web'] = m.root
    elif boundary in {'uuid', 'mac'}:
        other = ET.fromstring(ET.tostring(m.root)); other.find('name').text = 'other'
        if boundary == 'mac': other.find('uuid').text = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
        m.other['other'] = other
    elif boundary == 'path': m.state_path.write_text('{}')
    elif boundary == 'stale-stage': (vm.VM_DIR / '.web-native-restore-interrupted').mkdir()
    with pytest.raises(vm.KVMError): vm.cmd_backup_restore_native(m.args)
    assert not m.cmds and not m.disk.exists() and not m.cloud.exists()


def test_native_restore_dry_run_does_not_reconstruct(restore_host):
    m = restore_host; m.args.dry_run = True
    assert vm.cmd_backup_restore_native(m.args) == 0
    assert not m.cmds and not m.disk.exists() and not m.state_path.exists()


@pytest.mark.parametrize('failure', ['reconstruct', 'define', 'state'])
def test_native_restore_failure_boundaries(restore_host, monkeypatch, failure):
    m = restore_host; m.fail = failure
    if failure == 'state':
        original = vm.publish_native_record
        def fail(path, content):
            if path == m.state_path: raise vm.KVMError('injected state write failure')
            return original(path, content)
        monkeypatch.setattr(vm, 'publish_native_record', fail)
    with pytest.raises(vm.KVMError, match='injected'): vm.cmd_backup_restore_native(m.args)
    assert not m.state_path.exists()
    if failure == 'reconstruct':
        assert not m.disk.exists() and not list(vm.VM_DIR.glob('.web-native-restore-*'))
    else:
        assert m.disk.exists() and m.cloud.exists()
        stage, = vm.VM_DIR.glob('.web-native-restore-*')
        assert (stage / 'RECOVERY.txt').is_file()
        with pytest.raises(vm.KVMError): vm.cmd_backup_restore_native(m.args)


def setup_os_change(m, monkeypatch, *, fail=False):
    root = m.root; root.set('type', 'kvm')
    os = ET.SubElement(root, 'os'); ET.SubElement(os, 'type', {'arch':'x86_64','machine':'q35'}).text = 'hvm'
    devices = root.find('devices'); devices.remove(devices.findall('interface')[0])
    devices.find('disk/target').set('bus','virtio')
    ET.SubElement(devices.find('interface'), 'model', {'type':'virtio'})
    metadata = ET.SubElement(root, 'metadata'); ET.SubElement(metadata, '{urn:custom}keep').text = 'preserve'
    old = ET.SubElement(metadata, vm.LIBOSINFO_NS + 'libosinfo'); ET.SubElement(old, vm.LIBOSINFO_NS+'os', {'id':'http://debian.org/debian/13'})
    full_id = 'http://ubuntu.com/ubuntu/24.04'
    original = vm.run
    def run(cmd, **kw):
        if cmd[0] == 'osinfo-query':
            rows = (f'ubuntu24.04 | Ubuntu | 24.04 | {full_id}\n'
                    'almalinux10 | AlmaLinux | 10 | https://os.example/almalinux/10\n')
            return subprocess.CompletedProcess(cmd, 0, rows, '')
        if cmd[:4] == ['virsh','-c',vm.LIBVIRT_URI,'metadata']:
            m.cmds.append(cmd)
            if fail: raise vm.KVMError('injected metadata failure')
            data = ET.fromstring(cmd[-1]); assert data.tag == vm.LIBOSINFO_NS+'libosinfo'
            metadata.remove(old); metadata.append(data)
            return subprocess.CompletedProcess(cmd,0,'','')
        return original(cmd, **kw)
    monkeypatch.setattr(vm, 'run', run)
    m.args.os='ubuntu24.04'
    return full_id


def test_native_cross_os_only_changes_policy_and_os_metadata(native, monkeypatch):
    m = native; full_id = setup_os_change(m, monkeypatch)
    before = vm.native_os_xml_without_info(m.root)
    assert vm.cmd_reinstall(m.args) == 0
    assert vm.native_os_xml_without_info(m.root) == before
    assert m.root.find(f'./metadata/{vm.LIBOSINFO_NS}libosinfo/{vm.LIBOSINFO_NS}os').get('id') == full_id
    assert vm.read_provisioning('web')['image']['distro'] == 'ubuntu24.04'
    assert m.data.read_bytes() == b'customer data'
    assert not any('undefine' in c for c in m.cmds)


def test_native_reinstall_v2_keeps_alias_and_exact_release(native, monkeypatch):
    setup_os_change(native, monkeypatch)
    monkeypatch.setattr(vm, 'local_cpu_flags', lambda: vm.X86_V2)
    ET.SubElement(native.root, 'cpu', mode='host-passthrough')
    native.args.os = 'almalinux10-v2'
    assert vm.cmd_reinstall(native.args) == 0
    assert vm.read_provisioning('web')['image']['distro'] == 'almalinux10-v2'
    info = native.root.find(f'./metadata/{vm.LIBOSINFO_NS}libosinfo/{vm.LIBOSINFO_NS}os')
    assert info.get('id') == 'https://os.example/almalinux/10'


def test_native_reinstall_v2_rejects_previous_release(native, monkeypatch):
    setup_os_change(native, monkeypatch)
    monkeypatch.setattr(vm, 'local_cpu_flags', lambda: vm.X86_V2)
    native.args.os = 'almalinux10-v2'
    row = 'almalinux9 | AlmaLinux | 9 | https://os.example/almalinux/9\n'
    monkeypatch.setattr(vm, 'run', lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, row, ''))
    with pytest.raises(vm.KVMError, match='exact OS ID for almalinux10'):
        vm.cmd_reinstall(native.args)
    assert native.disk.read_bytes() == b'old system disk'


@pytest.mark.parametrize('dry_run', [True, False])
@pytest.mark.parametrize('override', [True, False])
def test_native_reinstall_checks_persistent_cpu_before_stop(native, monkeypatch, dry_run, override):
    m = native
    setup_os_change(m, monkeypatch)
    m.running = m.args.force = True
    m.args.dry_run = dry_run
    if override:
        m.args.os = 'almalinux10-v2'
    else:
        m.args.os = None
        m.policy['image']['distro'] = 'almalinux10-v2'
        m.policy_path.write_bytes(vm.native_policy_bytes(m.policy))
    cpu = ET.SubElement(m.root, 'cpu', mode='host-passthrough')
    ET.SubElement(cpu, 'feature', name='sse4.2', policy='disable')
    monkeypatch.setattr(vm, 'local_cpu_flags', lambda: vm.X86_V3)
    before = m.policy_path.read_bytes()
    with pytest.raises(vm.KVMError, match='almalinux10-v2 requires x86-64-v2.*sse4_2'):
        vm.cmd_reinstall(m.args)
    assert m.running and not m.cmds and m.policy_path.read_bytes() == before
    assert m.disk.read_bytes() == b'old system disk'


def test_native_cross_os_metadata_failure_retains_recovery(native, monkeypatch):
    m = native; setup_os_change(m, monkeypatch, fail=True)
    before = m.policy_path.read_bytes()
    with pytest.raises(vm.KVMError, match='injected metadata failure'): vm.cmd_reinstall(m.args)
    assert m.policy_path.read_bytes() == before
    stage, = m.disk.parent.glob('.web-native-reinstall-*')
    assert (stage / 'original.qcow2').read_bytes() == b'old system disk'
    assert (stage / 'domain.xml').exists() and not m.auto


@pytest.mark.parametrize('kind', ['uefi', 'custom', 'no-osinfo', 'nonvirtio'])
def test_native_cross_os_refuses_unsupported_configuration(native, monkeypatch, kind):
    m = native; setup_os_change(m, monkeypatch)
    if kind == 'uefi': ET.SubElement(m.root.find('os'), 'loader').text = '/firmware'
    if kind == 'custom': m.args.image_url = 'https://example.test/unknown.qcow2'; m.args.os = None
    if kind == 'nonvirtio': m.root.find('./devices/interface/model').set('type','e1000')
    if kind == 'no-osinfo': monkeypatch.setattr(vm, 'run', lambda cmd, **kw: subprocess.CompletedProcess(cmd,0,'',''))
    with pytest.raises(vm.KVMError): vm.cmd_reinstall(m.args)
    assert m.disk.read_bytes() == b'old system disk' and not m.cmds


def test_shared_lock_serializes_companions_and_main(host, monkeypatch):
    monkeypatch.setattr(nat, 'state_dir', lambda: vm.STATE_DIR)
    monkeypatch.setattr(forward, 'state_dir', lambda: vm.STATE_DIR)
    @vm.lifecycle_exclusive
    def operation(args):
        with pytest.raises(nat.NatIpError, match='lifecycle lock'):
            with nat.nat_ip_lock(): pass
        with pytest.raises(forward.ForwardError, match='lifecycle lock'):
            with forward.forward_lock(): pass
        return 0
    assert operation(None) == 0
    with nat.nat_ip_lock():
        with pytest.raises(vm.KVMError, match='lifecycle operation'): operation(None)
        with pytest.raises(forward.ForwardError, match='lifecycle lock'):
            with forward.forward_lock(): pass
    with forward.forward_lock():
        with pytest.raises(nat.NatIpError, match='lifecycle lock'):
            with nat.nat_ip_lock(): pass
    assert not (vm.STATE_DIR / '.lifecycle-lock').exists()
