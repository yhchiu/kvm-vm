"""Offline contract tests for v3 migration staging, never touching libvirt."""
import argparse
import importlib.util
from importlib.machinery import SourceFileLoader
import json
from pathlib import Path
import stat
import xml.etree.ElementTree as ET

import pytest
import yaml

loader = SourceFileLoader('native_migration', str(Path(__file__).resolve().parents[1] / 'kvm-vm'))
spec = importlib.util.spec_from_loader(loader.name, loader)
vm = importlib.util.module_from_spec(spec)
loader.exec_module(vm)
UUID = '12345678-1234-1234-1234-123456789abc'
MAC = '52:54:00:ab:cd:ef'


@pytest.fixture
def host(tmp_path, monkeypatch):
    for attr, name in [('STATE_DIR','state'), ('DEF_DIR','defs'), ('VM_DIR','disks'), ('CLOUD_DIR','cloud'), ('PROVISIONING_DIR','provisioning')]:
        p = tmp_path / name
        p.mkdir()
        monkeypatch.setattr(vm, attr, p)
    cloud = vm.CLOUD_DIR / 'web'
    cloud.mkdir()
    disk = vm.VM_DIR / 'web.qcow2'
    disk.touch()
    seed = cloud / 'seed.img'
    seed.touch()
    (cloud / 'meta-data').write_text('instance-id: iid-original\n')
    raw = {'vm': {'name': 'web', 'vcpus': 2, 'memory_mib': 2048},
           'storage': {'image': {'distro': 'debian13'}},
           'network': {'mode':'bridge','bridge':'br0','mac':MAC,
                       'ipv4': {'method':'static','address':'192.0.2.10/24','gateway':'192.0.2.1'},
                       'ipv6': {'method':'static','address':'2001:db8::10/64','gateway':'fe80::1'}},
           'cloud_init': {'ssh_authorized_keys':['ssh-ed25519 AAAATEST'], 'runcmd':[['echo','test']]}}
    cfg = vm.normalize_definition(raw)
    definition = vm.DEF_DIR / 'web.yaml'
    definition.write_text(yaml.safe_dump(cfg))
    state = {'version':1,'name':'web','managed_by':'kvm-vm','disk':str(disk),
             'cloud_dir':str(cloud),'seed':str(seed),'instance_id':'iid-original',
             'definition':str(definition),'definition_source':str(tmp_path / 'template.yaml'),
             'source':{'type':'base-image','path':'/base/debian.qcow2'}}
    sp = vm.STATE_DIR / 'web.json'
    sp.write_text(json.dumps(state))
    xml = ET.fromstring(f'''<domain><name>web</name><uuid>{UUID}</uuid><vcpu>8</vcpu><devices>
       <disk type="file" device="disk"><source file="{disk}"/><target dev="vda"/></disk>
       <disk type="file" device="cdrom"><source file="{seed}"/><readonly/></disk>
       <interface type="bridge"><mac address="52:54:00:00:00:01"/><source bridge="other"/></interface>
       <interface type="bridge"><mac address="{MAC}"/><source bridge="br1"/><alias name="ua-primary"/></interface>
       </devices></domain>''')
    monkeypatch.setattr(vm, 'read_domain_config', lambda name, **kw: xml)
    monkeypatch.setattr(vm, 'require_commands', lambda commands: None)
    return cfg, state, xml, definition, sp


def test_projection_ignores_env_and_hardware(host, monkeypatch):
    cfg, *_ = host
    monkeypatch.setenv('KVM_VM_IPV4','disabled')
    monkeypatch.setenv('KVM_VM_OS','bad')
    monkeypatch.setenv('KVM_VM_VCPUS','broken')
    policy = vm.project_provisioning(cfg, vm.DEF_DIR)
    assert set(policy) == {'version','image','network','cloud_init'}
    assert policy['network']['ipv4']['address'] == '192.0.2.10/24'
    assert set(policy['network']) == {'ipv4','ipv6'}
    assert vm.provisioning_network_data(policy, MAC) == vm.cloud_network_data(cfg)
    assert policy['cloud_init']['runcmd'] == [['echo','test']]


def test_clone_without_image(host):
    cfg, *_ = host
    cfg['storage']['image'] = {'distro':None,'url':None,'path':None,'sha256':None}
    assert vm.project_provisioning(cfg, vm.DEF_DIR)['image']['distro'] is None


@pytest.mark.parametrize('mutation', ['hardware','bad-ipv6','bad-key','relative-image','bad-hash','bad-bool'])
def test_invalid_policy(host, mutation):
    cfg, *_ = host
    policy = vm.project_provisioning(cfg, vm.DEF_DIR)
    if mutation == 'hardware': policy['vm'] = {'vcpus': 8}
    if mutation == 'bad-ipv6': policy['network']['ipv6']['address'] = '192.0.2.1/24'
    if mutation == 'bad-key': policy['cloud_init']['ssh_authorized_keys'] = ['file:relative.pub']
    if mutation == 'relative-image': policy['image'] = {'path':'relative.qcow2'}
    if mutation == 'bad-hash': policy['image']['sha256'] = 'not-hash'
    if mutation == 'bad-bool': policy['cloud_init']['qemu_guest_agent'] = 'false'
    with pytest.raises(vm.KVMError): vm.validate_provisioning(policy)


def test_relative_key_preserves_origin(host):
    cfg, *_ = host
    cfg['cloud_init']['ssh_authorized_keys'] = ['file:key.pub']
    assert vm.project_provisioning(cfg, vm.DEF_DIR)['cloud_init']['ssh_authorized_keys'] == ['file:' + str(vm.DEF_DIR / 'key.pub')]


def test_staging_dry_run_and_idempotency(host, capsys):
    cfg, state, xml, definition, sp = host
    before = (definition.read_bytes(), sp.read_bytes())
    parser = vm.build_parser()
    args = parser.parse_args(['migrate','prepare','web','--dry-run'])
    assert args.func(args) == 0
    assert 'READY' in capsys.readouterr().out
    assert not (vm.STATE_DIR / 'migrations').exists()
    args = parser.parse_args(['migrate','prepare','web','--yes'])
    assert args.func(args) == 0
    path = vm.migration_stage_path('web')
    native = json.loads((path / 'state.json').read_text())
    assert native['uuid'] == UUID
    assert native['primary_nic'] == {'alias':'ua-primary','mac_at_binding':MAC}
    assert 'definition' not in native and 'network' not in native
    assert (definition.read_bytes(), sp.read_bytes()) == before
    assert not list(vm.PROVISIONING_DIR.iterdir())
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in path.iterdir())
    assert args.func(args) == 0
    cfg['cloud_init']['ssh_port'] = 2222
    definition.write_text(yaml.safe_dump(cfg))
    assert args.func(args) == 1
    assert 'Stale' in capsys.readouterr().err


@pytest.mark.parametrize('mutation', ['wrong-mac','wrong-disk','wrong-seed','wrong-instance','duplicate-nic','live-uuid','symlink','snapshot'])
def test_unsafe_migration_rejected(host, mutation, monkeypatch):
    cfg, state, xml, definition, sp = host
    if mutation == 'wrong-mac': xml.findall('./devices/interface')[1].find('mac').set('address','52:54:00:11:22:33')
    if mutation == 'wrong-disk': xml.find('./devices/disk/source').set('file','/other.qcow2')
    if mutation == 'wrong-seed': xml.findall('./devices/disk')[1].find('source').set('file','/other.iso')
    if mutation == 'wrong-instance': (vm.CLOUD_DIR / 'web' / 'meta-data').write_text('instance-id: wrong')
    if mutation == 'duplicate-nic': xml.find('devices').append(ET.fromstring(ET.tostring(xml.findall('./devices/interface')[1])))
    if mutation == 'live-uuid':
        live = ET.fromstring(ET.tostring(xml)); live.find('uuid').text = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
        monkeypatch.setattr(vm,'read_domain_config',lambda name,inactive=True: xml if inactive else live)
    if mutation == 'symlink':
        target = definition.with_suffix('.bak'); definition.rename(target); definition.symlink_to(target)
    if mutation == 'snapshot': vm.snapshot_dir('web').mkdir(parents=True)
    with pytest.raises(vm.KVMError): vm.prepare_native_migration('web')
    assert not (vm.STATE_DIR / 'migrations').exists()


def test_read_domain_config_uses_inactive(monkeypatch):
    calls = []
    def output(cmd):
        calls.append(cmd)
        return f'<domain><name>web</name><uuid>{UUID}</uuid></domain>'
    monkeypatch.setattr(vm, 'output', output)
    assert vm.read_domain_config('web').findtext('uuid') == UUID
    assert calls[0][-1] == '--inactive'
    with pytest.raises(vm.KVMError): vm.read_domain_config('other')


def test_exact_capacity_and_policy_reader(host, monkeypatch):
    cfg, legacy, root, *_ = host
    state = vm.project_native_state('web', legacy, cfg, root)
    policy = vm.project_provisioning(cfg, vm.DEF_DIR)
    (vm.PROVISIONING_DIR / 'web.yaml').write_text(yaml.safe_dump(policy))
    assert vm.read_provisioning('web') == policy
    calls = []
    def info(path, *, shared):
        calls.append((path, shared))
        return {'virtual-size': 12345678901, 'actual-size': 42}
    monkeypatch.setattr(vm, 'qemu_img_info', info)
    assert vm.native_system_capacity('web', state, root, shared=True) == 12345678901
    assert calls == [(Path(state['disk']), True)]


def test_stage_failure_retains_legacy(host, monkeypatch):
    _, _, _, definition, sp = host
    before = (definition.read_bytes(), sp.read_bytes())
    files = vm.prepare_native_migration('web')
    def fail(*args):
        raise OSError('simulated staging rename failure')
    monkeypatch.setattr(vm.os, 'rename', fail)
    with pytest.raises(OSError):
        vm.stage_native_migration('web', files)
    assert (definition.read_bytes(), sp.read_bytes()) == before
    assert not list((vm.STATE_DIR / 'migrations').iterdir())


def test_migration_through_disk_directory_link(host, capsys):
    cfg, state, root, definition, sp = host
    physical = vm.VM_DIR.with_name('physical')
    vm.VM_DIR.rename(physical)
    vm.VM_DIR.symlink_to(physical, target_is_directory=True)
    for action in ('status', 'prepare', 'activate'):
        argv = ['migrate', action, 'web']
        if action != 'status':
            argv.append('--yes')
        args = vm.build_parser().parse_args(argv)
        assert args.func(args) == 0
        assert str(physical / 'web.qcow2') in capsys.readouterr().err
    assert json.loads(sp.read_text())['disk'] == state['disk']


def test_migration_rejects_disk_file_link(host):
    disk = vm.VM_DIR / 'web.qcow2'
    target = disk.rename(disk.with_suffix('.original'))
    disk.symlink_to(target)
    with pytest.raises(vm.KVMError, match='System disk is a symlink'):
        vm.prepare_native_migration('web')
