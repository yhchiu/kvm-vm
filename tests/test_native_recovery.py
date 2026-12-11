"""Offline native recovery and publication; use real files, simulated domains."""
import copy
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest
import yaml

from test_native_migration import host, vm, UUID  # noqa: F401
import test_snapshot as snap


def enable(host, monkeypatch):
    cfg, legacy, root, definition, state_path = host
    monkeypatch.setattr(vm, 'NATIVE_CUTOVER_ENABLED', True)
    files = vm.prepare_native_migration('web')
    vm.stage_native_migration('web', files)
    return files


def test_activation_state_last_and_idempotent(host, monkeypatch):
    files = enable(host, monkeypatch)
    cfg, legacy, root, definition, state_path = host
    before = definition.read_bytes()
    vm.activate_native_migration('web')
    assert json.loads(state_path.read_bytes())['uuid'] == UUID
    assert (vm.PROVISIONING_DIR / 'web.yaml').read_bytes() == files['provisioning.yaml']
    assert definition.read_bytes() == before
    assert (vm.migration_stage_path('web') / 'legacy-state.json').read_bytes() == files['legacy-state.json']
    vm.activate_native_migration('web')


def test_activation_partial_publication_blocks_retry(host, monkeypatch):
    files = enable(host, monkeypatch)
    *_, definition, state_path = host
    def fail(*args):
        raise OSError('injected state failure')
    monkeypatch.setattr(vm, 'replace_record_bytes', fail)
    with pytest.raises(OSError):
        vm.activate_native_migration('web')
    assert state_path.read_bytes() == files['legacy-state.json']
    assert (vm.PROVISIONING_DIR / 'web.yaml').read_bytes() == files['provisioning.yaml']
    with pytest.raises(vm.KVMError, match='already exists'):
        vm.activate_native_migration('web')


def test_activation_rejects_stale_stage(host, monkeypatch):
    enable(host, monkeypatch)
    host[2].find('vcpu').text = '12'
    with pytest.raises(vm.KVMError, match='stale'):
        vm.activate_native_migration('web')
    assert not list(vm.PROVISIONING_DIR.iterdir())


def test_native_save_state_has_no_effective_yaml(host, monkeypatch):
    cfg, legacy, root, definition, state_path = host
    monkeypatch.setattr(vm, 'NATIVE_CUTOVER_ENABLED', True)
    definition.unlink(); state_path.unlink()
    vm.save_state(cfg, Path(legacy['disk']), legacy['source'], legacy['instance_id'], definition)
    assert not definition.exists()
    assert vm.load_state('web')['version'] == 2
    assert set(vm.read_provisioning('web')) == {'version','image','network','cloud_init'}


def test_gate_is_still_closed(host, monkeypatch):
    """Closed builds refuse activation. Open builds still require a fresh stage.

    The default follows NATIVE_CUTOVER_ENABLED. Forcing the gate closed keeps
    the production refusal covered after the lab or release build turns it on.
    """
    if vm.NATIVE_CUTOVER_ENABLED:
        with pytest.raises(vm.KVMError, match='staged migration'):
            vm.activate_native_migration('web')
    else:
        assert not vm.NATIVE_CUTOVER_ENABLED
        with pytest.raises(vm.KVMError, match='not active'):
            vm.activate_native_migration('web')
    monkeypatch.setattr(vm, 'NATIVE_CUTOVER_ENABLED', False)
    with pytest.raises(vm.KVMError, match='not active'):
        vm.activate_native_migration('web')


@pytest.fixture
def native_snapshot(tmp_path, monkeypatch):
    h = snap.Host(tmp_path, monkeypatch)
    m = snap.kvm_vm
    directory = tmp_path / 'provisioning'; directory.mkdir()
    monkeypatch.setattr(m, 'PROVISIONING_DIR', directory)
    monkeypatch.setattr(m, 'NATIVE_CUTOVER_ENABLED', True)
    original_xml = h.xml
    h.extra_devices = '<interface type="network"><source network="default"/><mac address="52:54:00:99:88:77"/></interface>'
    monkeypatch.setattr(h, 'xml', lambda: original_xml().replace('uuid-1', UUID))
    (h.seed.parent / 'meta-data').write_text('instance-id: original-instance\n')
    cfg = yaml.safe_load(h.definition.read_text())
    legacy = m.load_state('test01')
    native = m.project_native_state('test01', legacy, cfg, ET.fromstring(h.xml()))
    h.manifest.write_text(json.dumps(native))
    policy = directory / 'test01.yaml'
    policy.write_bytes(m.native_policy_bytes(m.project_provisioning(cfg, h.definition.parent)))
    return h, m, policy


def test_native_snapshot_rolls_back_management_and_disk(native_snapshot):
    h, m, policy = native_snapshot
    original = m.read_provisioning('test01')
    legacy = h.definition.read_bytes()
    assert snap.create() == 0
    directory = m.snapshot_dir('test01')
    assert not (directory / 'effective.yaml').exists()
    assert m.read_native_management(directory, 'test01')[1] == original
    modified = copy.deepcopy(original); modified['cloud_init']['ssh_port'] = 2222
    policy.write_bytes(m.native_policy_bytes(modified))
    h.seed.write_bytes(b'changed seed'); h.write(b'changed data'); h.vcpus = 8
    assert snap.rollback(no_start=True) == 0
    assert m.read_provisioning('test01') == original
    assert h.seed.read_bytes() == b'seed'
    assert h.definition.read_bytes() == legacy
    assert h.guest_data() == b'data at the recovery point'
    assert h.vcpus == 1


@pytest.mark.parametrize('change', ['tamper', 'uuid', 'extra-cloud'])
def test_native_rollback_refuses_before_mutation(native_snapshot, change):
    h, m, policy = native_snapshot
    assert snap.create() == 0
    if change == 'tamper':
        (m.snapshot_dir('test01') / 'provisioning.yaml').write_text('version: 1\n')
    if change == 'uuid':
        state = json.loads(h.manifest.read_text()); state['uuid'] = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
        h.manifest.write_text(json.dumps(state))
    if change == 'extra-cloud':
        (h.seed.parent / 'extra').write_text('unexpected')
    before = h.files()
    with pytest.raises(m.KVMError):
        snap.rollback()
    assert h.files() == before
    assert h.power == 'running'


def test_native_snapshot_delete_keeps_current_writes(native_snapshot):
    h, m, policy = native_snapshot
    assert snap.create() == 0
    h.write(b'keep')
    assert snap.delete() == 0
    assert h.guest_data() == b'keep'


def test_native_management_reader_does_not_need_source_host(native_snapshot, tmp_path):
    h, m, policy = native_snapshot
    assert snap.create() == 0
    directory = m.snapshot_dir('test01')
    h.seed.unlink(); h.base.unlink()  # sealed management bundle still verifies
    state, _, _ = m.read_native_management(directory, 'test01')
    assert state['uuid'] == UUID
    assert m.cmd_backup_check_management(type('Args', (), {'name':'test01','directory':str(directory)})()) == 0


def test_native_backup_capture_and_portable_mapping(native_snapshot, tmp_path, monkeypatch):
    h, m, policy_path = native_snapshot
    xml = h.xml
    monkeypatch.setattr(h, 'xml', lambda: xml().replace('<os>', '<os><type arch="x86_64" machine="pc-q35-9.2">hvm</type>').replace('<devices>', '<devices><emulator>/usr/bin/qemu-system-x86_64</emulator>'))
    destination = tmp_path / 'management'
    args = type('Args', (), {'name':'test01','directory':str(destination)})()
    assert m.cmd_backup_capture_management(args) == 0
    original = m.read_native_management(destination, 'test01')[0]
    assert original['disk'] == str(h.base)
    assert not (destination / 'effective.yaml').exists()
    assert m.cmd_backup_check_management(args) == 0
    with pytest.raises(m.KVMError, match='already exists'):
        m.cmd_backup_capture_management(args)
    # Destination host must not need the original image or seed paths.
    disks = tmp_path / 'destination-disks'; disks.mkdir()
    clouds = tmp_path / 'destination-cloud'; clouds.mkdir()
    monkeypatch.setattr(m,'VM_DIR',disks)
    monkeypatch.setattr(m,'CLOUD_DIR',clouds)
    h.base.unlink(); h.seed.unlink()
    state, policy, domain = m.plan_native_management_restore('test01', destination,
        disks / 'test01.qcow2', clouds / 'test01', machine='pc-q35-10.1', emulator='/usr/libexec/qemu-kvm')
    assert state['uuid'] == original['uuid']
    assert state['disk'] == str(disks / 'test01.qcow2')
    assert state['seed'] == str(clouds / 'test01' / 'seed.img')
    assert domain.find('./devices/disk[@device="disk"]/source').get('file') == state['disk']
    assert domain.find('./devices/disk[@device="cdrom"]/source').get('file') == state['seed']
    assert domain.find('./os/type').get('machine') == 'pc-q35-10.1'
    assert domain.findtext('./devices/emulator') == '/usr/libexec/qemu-kvm'
    assert policy == m.read_provisioning('test01')
    assert not (disks / 'test01.qcow2').exists()
    with pytest.raises(m.KVMError, match='outside canonical'):
        m.plan_native_management_restore('test01', destination, tmp_path / 'wrong.qcow2', clouds / 'test01',
                                         machine='q35', emulator='/usr/libexec/qemu-kvm')


def test_native_directories_cannot_alias_legacy(host, monkeypatch):
    monkeypatch.setattr(vm, 'PROVISIONING_DIR', vm.DEF_DIR)
    with pytest.raises(vm.KVMError, match='must be distinct'):
        vm.validate_native_directories()


@pytest.mark.parametrize('action', ['delete', 'rollback'])
def test_snapshot_through_directory_link(native_snapshot, action):
    h, m, _ = native_snapshot
    physical = m.VM_DIR.with_name('physical')
    m.VM_DIR.rename(physical)
    m.VM_DIR.symlink_to(physical, target_is_directory=True)
    original = h.guest_data()
    assert snap.create() == 0
    h.write(b'after snapshot')
    if action == 'delete':
        assert snap.delete() == 0
        assert h.guest_data() == b'after snapshot'
    else:
        assert snap.rollback(no_start=True) == 0
        assert h.guest_data() == original
    assert list(physical.iterdir()) == [physical / h.base.name]
