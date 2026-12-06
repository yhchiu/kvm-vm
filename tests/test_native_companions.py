"""Phase 5–6: mixed inventories and native consumers, no real libvirt."""
import copy
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest
import yaml

from test_native_migration import host, vm, UUID, MAC  # noqa: F401
from test_configuration_drift import c as checker
from test_guest_ip_tool import m as guest_ip


def load_tool(name):
    loader = importlib.machinery.SourceFileLoader(name, str(Path(__file__).resolve().parents[1] / 'tools' / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    loader.exec_module(mod)
    return mod


nat = load_tool('kvm-vm-nat-ip')
forward = load_tool('kvm-vm-forward')


@pytest.fixture
def records(host, monkeypatch):
    cfg, old, root, definition, sp = host
    state = vm.project_native_state('web', old, cfg, root)
    sp.write_text(json.dumps(state))
    policy = vm.project_provisioning(cfg, definition.parent)
    path = vm.PROVISIONING_DIR / 'web.yaml'
    path.write_text(yaml.safe_dump(policy))
    cloud = Path(state['cloud_dir'])
    (cloud / 'network-config').write_text(yaml.safe_dump(vm.provisioning_network_data(policy, MAC)))
    monkeypatch.setattr(vm, 'NATIVE_CUTOVER_ENABLED', True)
    monkeypatch.setattr(vm, 'domain_state', lambda name: 'shut off')
    return state, policy, root, path, definition


def test_native_inventory_uses_current_bridge_and_ignores_stale_yaml(records, monkeypatch):
    state, policy, root, path, definition = records
    # Legacy YAML still says br0; persistent XML says br1.
    assert vm.native_inventory_network('web', state)['bridge'] == 'br1'
    monkeypatch.setattr(vm, 'local_host_interface_ips', lambda: {})
    monkeypatch.setattr(vm, 'run', lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, 'web\n' if '--all' in cmd else '', ''))
    cfg = {'vm': {'name': 'other'}, 'network': {'mode': 'bridge', 'bridge': 'br1', 'ipv4': policy['network']['ipv4']}}
    with pytest.raises(vm.KVMError, match='provisioning on'):
        vm.check_local_ip_conflicts(cfg)
    cfg['network']['bridge'] = 'br0'
    assert vm.check_local_ip_conflicts(cfg) == []


def test_mixed_inventory_checks_legacy_and_native(records, monkeypatch):
    state, policy, root, path, definition = records
    legacy = yaml.safe_load(definition.read_text())
    legacy['vm']['name'] = 'old'
    (vm.DEF_DIR / 'old.yaml').write_text(yaml.safe_dump(legacy))
    monkeypatch.setattr(vm, 'local_host_interface_ips', lambda: {})
    monkeypatch.setattr(vm, 'run', lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, 'web\nold\n' if '--all' in cmd else '', ''))
    cfg = {'vm': {'name': 'other'}, 'network': {'mode': 'bridge', 'bridge': 'br0', 'ipv4': policy['network']['ipv4']}}
    with pytest.raises(vm.KVMError, match="existing VM 'old'"):
        vm.check_local_ip_conflicts(cfg)


def test_native_inventory_refuses_wrong_uuid(records, monkeypatch):
    state, policy, root, path, definition = records
    root.find('uuid').text = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
    monkeypatch.setattr(vm, 'local_host_interface_ips', lambda: {})
    monkeypatch.setattr(vm, 'run', lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, 'web\n' if '--all' in cmd else '', ''))
    with pytest.raises(vm.KVMError, match='Cannot verify native IP inventory'):
        vm.check_local_ip_conflicts({'vm': {'name': 'other'}, 'network': {'mode': 'bridge', 'bridge': 'br1', 'ipv4': policy['network']['ipv4']}})


def test_native_inventory_gate_does_not_hide_claim(records, monkeypatch):
    state, *_ = records
    monkeypatch.setattr(vm, 'NATIVE_CUTOVER_ENABLED', False)
    assert vm.native_inventory_network('web', state)['ipv6']['address'] == '2001:db8::10/64'


def test_native_network_write_preserves_other_policy_and_legacy(records):
    state, policy, root, path, definition = records
    before = definition.read_bytes()
    state_before = (vm.STATE_DIR / 'web.json').read_bytes()
    cfg = vm.native_operation_config('web', state, policy, root)
    desired = copy.deepcopy(cfg)
    desired['network']['ipv6']['address'] = '2001:db8::20/64'
    vm.save_network_policy(path, cfg, desired)
    actual = vm.read_provisioning('web')
    assert actual['image'] == policy['image'] and actual['cloud_init'] == policy['cloud_init']
    assert actual['network']['ipv4'] == policy['network']['ipv4']
    assert actual['network']['ipv6']['address'] == '2001:db8::20/64'
    assert set(actual['network']) == {'ipv4', 'ipv6'}
    assert before == definition.read_bytes()
    assert state_before == (vm.STATE_DIR / 'web.json').read_bytes()
    with pytest.raises(vm.KVMError, match='changed'):
        vm.save_network_policy(path, cfg, desired)


def test_native_nat_policy_binding_and_gate(records, monkeypatch):
    state, policy, root, path, definition = records
    nic = vm.native_primary_nic(root, state['primary_nic'])
    nic.set('type','network')
    nic.find('source').attrib = {'network':'default'}
    assert vm.companion_nat_policy('web', 'default', MAC)['network']['ipv4'] == policy['network']['ipv4']
    for network, mac in [('other', MAC), ('default', '52:54:00:00:00:01'), ('default', None)]:
        with pytest.raises(vm.KVMError, match='Selected NAT interface'):
            vm.companion_nat_policy('web', network, mac)
    monkeypatch.setattr(vm, 'NATIVE_CUTOVER_ENABLED', False)
    with pytest.raises(vm.KVMError, match='not active'):
        vm.companion_nat_policy('web', 'default', MAC)


@pytest.mark.parametrize('tool,reader,error', [(nat, 'load_kvm_vm_ipv4_config', nat.NatIpError), (forward, 'load_kvm_vm_definition', forward.ForwardError)])
def test_nat_tools_never_fall_back_after_native_failure(records, monkeypatch, tool, reader, error):
    state, policy, root, path, definition = records
    monkeypatch.setenv('KVM_VM_STATE_DIR', str(vm.STATE_DIR))
    monkeypatch.setenv('KVM_VM_DEF_DIR', str(vm.DEF_DIR))
    monkeypatch.setenv('KVM_VM_PROVISIONING_DIR', str(vm.PROVISIONING_DIR))
    # Real imported core has its production gate disabled, even if legacy
    # definition still exists. It must fail before querying libvirt.
    with pytest.raises(error, match='Cannot verify native NAT policy'):
        getattr(tool, reader)('web', 'default', MAC)
    monkeypatch.setattr(tool, 'native_nat_definition', lambda *a: {'network': policy['network']})
    result = getattr(tool, reader)('web','default',MAC)
    assert result == ('static', '192.0.2.10') if tool is nat else result['network'] == policy['network']


def audit(records, monkeypatch, live=None, offline=False):
    state, policy, root, path, definition = records
    monkeypatch.setattr(checker, 'drift_core', lambda: vm)
    def command(args, **kw):
        cmd = args[3]
        if cmd == 'dumpxml': return ET.tostring(root if '--inactive' in args or live is None else live, encoding='unicode')
        if cmd == 'domstate': return 'shut off' if offline else 'running'
        if cmd == 'qemu-agent-command':
            return json.dumps({'return':[{'hardware-address':MAC,'ip-addresses':[{'ip-address':'192.0.2.10','prefix':24},{'ip-address':'2001:db8::10','prefix':64}]}]})
        raise AssertionError(args)
    monkeypatch.setattr(checker, 'run', command)
    return checker.drift_domain(['virsh','-c','qemu:///system'], 'web', state, policy, False)['drift']


def test_native_drift_uses_bound_nic_and_informational_hardware(records, monkeypatch):
    state, policy, root, path, definition = records
    ET.SubElement(root, 'memory', {'unit':'MiB'}).text = '8192'
    ET.SubElement(ET.SubElement(root,'os'),'type',{'machine':'q35'}).text='hvm'
    live = copy.deepcopy(root)
    live.find('vcpu').text = '4'
    rows = audit(records, monkeypatch, live)
    assert any(r['field']=='vm.vcpus' and r['status']=='DIFFERENT' for r in rows)
    assert not any(r['status']=='MISMATCH' for r in rows)
    assert any(r['field']=='network.ipv4' and r['status']=='MATCH' for r in rows)
    assert any(r['field']=='cloud_init.network_config' and r['status']=='MATCH' for r in rows)
    assert any(r['field']=='cloud_init.seed_contents' and r['status']=='UNKNOWN' for r in rows)


def test_native_drift_wrong_uuid_stops_before_guest_query(records, monkeypatch):
    state, policy, root, path, definition = records
    root.find('uuid').text = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
    rows = audit(records, monkeypatch)
    assert len(rows)==1 and rows[0]['field']=='domain.uuid' and rows[0]['status']=='MISMATCH'


def test_native_drift_seed_mismatch_and_offline_guest(records, monkeypatch):
    state, policy, root, path, definition = records
    (Path(state['cloud_dir']) / 'network-config').write_text('version: 2\n')
    rows = audit(records, monkeypatch, offline=True)
    assert any(r['field']=='cloud_init.network_config' and r['status']=='MISMATCH' for r in rows)
    assert any(r['field']=='network.ipv4' and r['status']=='UNKNOWN' for r in rows)


def test_native_drift_loads_provisioning_not_legacy(records, monkeypatch):
    state, policy, root, path, definition = records
    monkeypatch.setattr(checker, 'drift_core', lambda: vm)
    definition.unlink()
    assert checker.drift_definition('web', vm.STATE_DIR, yaml, vm.PROVISIONING_DIR) == (state, policy)
    path.unlink()
    with pytest.raises(ValueError, match='Missing or unsafe provisioning'):
        checker.drift_definition('web', vm.STATE_DIR, yaml, vm.PROVISIONING_DIR)


def test_native_nat_rejects_live_attachment_change(records, monkeypatch):
    state, policy, root, path, definition = records
    nic = vm.native_primary_nic(root, state['primary_nic'])
    nic.set('type','network'); nic.find('source').attrib = {'network':'default'}
    live = copy.deepcopy(root)
    vm.native_primary_nic(live, state['primary_nic']).find('source').set('network','other')
    monkeypatch.setattr(vm,'domain_state',lambda name: 'running')
    monkeypatch.setattr(vm,'read_domain_config',lambda name, inactive=True: root if inactive else live)
    with pytest.raises(vm.KVMError,match='Live and persistent'):
        vm.companion_nat_policy('web','default',MAC)


def test_native_guest_ip_config_only_writes_policy(records, monkeypatch):
    state, policy, root, path, definition = records
    # The guest writer intentionally supports only one NIC; the drift reader
    # supports an identity-bound primary among several NICs.
    devices = root.find('devices')
    devices.remove(devices.findall('interface')[0])
    monkeypatch.setattr(guest_ip,'core',vm)
    monkeypatch.setattr(vm,'domain_exists',lambda name: True)
    monkeypatch.setattr(vm,'check_recovery_metadata',lambda name: None)
    monkeypatch.setattr(vm,'check_disk_jobs',lambda name: None)
    monkeypatch.setattr(vm,'check_local_ip_conflicts',lambda cfg: [])
    monkeypatch.setattr(guest_ip,'xml',lambda *a: root)
    monkeypatch.setattr(guest_ip,'agent',lambda *a,**kw: pytest.fail('config-only must not run guest command'))
    args = guest_ip.parser().parse_args(['set','web','--ipv6','2001:db8::99/64','--config-only','--no-seed-update','--yes'])
    original = definition.read_bytes()
    # Decorator belongs to the originally imported core; bind its state dir
    # as well, so the shared lifecycle lock never touches the host default.
    from test_guest_ip_tool import c
    monkeypatch.setattr(c,'STATE_DIR',vm.STATE_DIR)
    assert guest_ip.change(args) == 0
    assert vm.read_provisioning('web')['network']['ipv6']['address']=='2001:db8::99/64'
    assert definition.read_bytes()==original
    assert not (vm.STATE_DIR / '.lifecycle-lock').exists()


def test_native_ipv6_conflict_without_runtime(records, monkeypatch):
    state, policy, root, path, definition = records
    monkeypatch.setattr(vm, 'local_host_interface_ips', lambda: {})
    monkeypatch.setattr(vm, 'run', lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, 'web\n' if '--all' in cmd else '', ''))
    cfg = {'vm': {'name': 'other'}, 'network': {'mode': 'bridge', 'bridge': 'br1', 'ipv6': policy['network']['ipv6']}}
    with pytest.raises(vm.KVMError, match='2001:db8::10'):
        vm.check_local_ip_conflicts(cfg)


def test_native_drift_summary_version_and_strict(records, monkeypatch, capsys):
    state, policy, root, path, definition = records
    monkeypatch.setattr(checker, 'drift_core', lambda: vm)
    monkeypatch.setattr(checker.shutil, 'which', lambda name: '/bin/mock')
    def command(args, **kw):
        if args[3] == 'list': return 'web\n'
        if args[3] == 'dumpxml': return ET.tostring(root, encoding='unicode')
        if args[3] == 'domstate': return 'shut off'
        raise AssertionError(args)
    monkeypatch.setattr(checker,'run',command)
    args = ['--drift','--state-dir',str(vm.STATE_DIR),'--provisioning-dir',str(vm.PROVISIONING_DIR),'--json','--strict']
    assert checker.main(args)==3
    report=json.loads(capsys.readouterr().out)
    assert report['schema_version']==2 and report['vms'][0]['record_version']==2
    assert report['summary']['MISMATCH']==0 and report['summary']['UNKNOWN']>0


def test_native_ip_recovery_after_guest_or_policy_failure(records, monkeypatch):
    state, policy, root, path, definition = records
    devices = root.find('devices')
    devices.remove(devices.findall('interface')[0])
    monkeypatch.setattr(guest_ip, 'core', vm)
    monkeypatch.setattr(vm, 'domain_exists', lambda name: True)
    monkeypatch.setattr(vm, 'check_recovery_metadata', lambda name: None)
    monkeypatch.setattr(vm, 'check_disk_jobs', lambda name: None)
    monkeypatch.setattr(vm, 'check_local_ip_conflicts', lambda cfg: [])
    monkeypatch.setattr(guest_ip, 'xml', lambda *a: root)
    monkeypatch.setattr(guest_ip, 'agent', lambda *a, **kw: pytest.fail('config-only must not run guest command'))
    from test_guest_ip_tool import c
    monkeypatch.setattr(c, 'STATE_DIR', vm.STATE_DIR)
    legacy_before = definition.read_bytes()
    state_before = (vm.STATE_DIR / 'web.json').read_bytes()
    save = vm.save_network_policy
    def write_and_interrupt(*a):
        save(*a)
        raise KeyboardInterrupt()
    monkeypatch.setattr(vm, 'save_network_policy', write_and_interrupt)
    opts = guest_ip.parser().parse_args(['set', 'web', '--ipv6', '2001:db8::99/64', '--config-only', '--no-seed-update', '--yes'])
    with pytest.raises(KeyboardInterrupt):
        guest_ip.change(opts)
    assert vm.read_provisioning('web')['network']['ipv6']['address'] == '2001:db8::99/64'
    assert guest_ip.journal_load('web')['phase'] == 'GUEST_APPLIED'
    monkeypatch.setattr(vm, 'save_network_policy', save)
    assert guest_ip.recover_ip_operation(guest_ip.parser().parse_args(['recover', 'web', '--rollback', '--yes'])) == 0
    assert vm.read_provisioning('web') == policy
    assert definition.read_bytes() == legacy_before
    assert (vm.STATE_DIR / 'web.json').read_bytes() == state_before
    assert not guest_ip.journal_path('web').exists()


@pytest.mark.parametrize('device_name,expected', [(None, 'MATCH'), ('eth0', 'MATCH'), ('other', 'MISMATCH')])
def test_resolute_network_seed_matches_by_mac(records, monkeypatch, device_name, expected):
    state, policy, _, _, definition = records
    policy['image']['distro'] = 'ubuntu26.04'
    cfg = yaml.safe_load(definition.read_text())
    cfg['storage']['image']['distro'] = 'ubuntu26.04'
    rendered = vm.cloud_network_data(cfg)
    assert rendered == vm.provisioning_network_data(policy, MAC)
    eth = rendered['ethernets']['eth0']
    assert eth['match'] == {'macaddress': MAC} and 'set-name' not in eth
    if device_name is not None:
        eth['set-name'] = device_name
    (Path(state['cloud_dir']) / 'network-config').write_text(yaml.safe_dump(rendered))
    rows = audit(records, monkeypatch)
    assert next(row['status'] for row in rows if row['field'] == 'cloud_init.network_config') == expected
