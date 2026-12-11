"""Phase 3–4: real filesystem commits with simulated hypervisor/image tools."""
import argparse
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from test_native_migration import host, vm, UUID, MAC  # noqa: F401

CAPACITY = 41 * 1024**3 + 512


@pytest.fixture
def native(host, tmp_path, monkeypatch):
    cfg, legacy, root, definition, state_path = host
    disk = Path(legacy['disk'])
    cloud = Path(legacy['cloud_dir'])
    seed = Path(legacy['seed'])
    disk.write_bytes(b'old system disk')
    seed.write_bytes(b'old seed')
    (cloud / 'user-data').write_bytes(b'old user data')
    (cloud / 'network-config').write_bytes(b'old network data')
    device = root.find('./devices/disk[@device="disk"]')
    ET.SubElement(device, 'driver', {'type':'qcow2','cache':'none','discard':'unmap'})
    ET.SubElement(device, 'iotune').append(ET.Element('total_iops_sec'))
    device.find('iotune/total_iops_sec').text = '300'
    ET.SubElement(root, 'memory', {'unit':'MiB'}).text = '8192'
    data = tmp_path / 'extra.qcow2'
    data.write_bytes(b'customer data')
    extra = ET.SubElement(root.find('devices'), 'disk', {'type':'file','device':'disk'})
    ET.SubElement(extra, 'source', {'file':str(data)})
    ET.SubElement(extra, 'target', {'dev':'vdb'})
    state = vm.project_native_state('web', legacy, cfg, root)
    state_path.write_text(json.dumps(state))
    policy = vm.project_provisioning(cfg, definition.parent)
    policy_path = vm.PROVISIONING_DIR / 'web.yaml'
    policy_path.write_text(yaml.safe_dump(policy))
    base = tmp_path / 'base.qcow2'
    base.write_bytes(b'base')
    m = SimpleNamespace(root=root, disk=disk, cloud=cloud, seed=seed, data=data, base=base,
                        state=state, state_path=state_path, policy=policy, policy_path=policy_path,
                        definition=definition, cmds=[], running=False, auto=True, managed_save=False,
                        fail=None, staged_sizes={})
    m.args = vm.build_parser().parse_args(['reinstall','web','--yes','--no-start'])
    monkeypatch.setattr(vm,'NATIVE_CUTOVER_ENABLED',True)
    monkeypatch.setattr(vm,'domain_exists',lambda n: True)
    monkeypatch.setattr(vm,'domain_state',lambda n: 'running' if m.running else 'shut off')
    monkeypatch.setattr(vm,'dominfo_map',lambda n: {'Persistent':'yes','Managed save':'yes' if m.managed_save else 'no',
                                                   'Autostart':'enable' if m.auto else 'disable'})
    monkeypatch.setattr(vm,'require_cloud_seed_generator',lambda: 'cloud-localds')
    monkeypatch.setattr(vm,'check_recovery_metadata',lambda n: None)
    monkeypatch.setattr(vm,'checked_domain_disk',lambda *a,**kw: disk)
    monkeypatch.setattr(vm,'check_storage_dependents',lambda *a: None)
    monkeypatch.setattr(vm,'validate_network_attachment',lambda n: None)
    monkeypatch.setattr(vm,'check_local_ip_conflicts',lambda *a,**kw: [])
    monkeypatch.setattr(vm,'acquire_base_image',lambda *a: base)
    monkeypatch.setattr(vm,'local_base_image',lambda *a: base)
    monkeypatch.setattr(vm,'restore_selinux',lambda paths: None)
    def info(path, **kw):
        return {'format':'qcow2','virtual-size': (1024**3 if path == base else m.staged_sizes.get(path,CAPACITY))}
    monkeypatch.setattr(vm,'qemu_img_info',info)
    def seedgen(seed, user, meta, net):
        if m.fail == 'seed': raise vm.KVMError('injected seed failure')
        seed.write_bytes(b'new seed')
    monkeypatch.setattr(vm,'create_cloud_seed',seedgen)
    def run(cmd, **kw):
        m.cmds.append(cmd)
        if cmd[:2] == ['qemu-img','convert']:
            dst = Path(cmd[-1]); dst.write_bytes(b'new system disk'); m.staged_sizes[dst] = 1024**3
        elif cmd[:2] == ['qemu-img','resize']:
            m.staged_sizes[Path(cmd[-2])] = int(cmd[-1])
        elif cmd[:4] == ['virsh','-c',vm.LIBVIRT_URI,'destroy']:
            assert cmd[4] == UUID; m.running = False
        elif cmd[:4] == ['virsh','-c',vm.LIBVIRT_URI,'autostart']:
            assert cmd[4] == UUID; m.auto = '--disable' not in cmd
        elif cmd[:4] == ['virsh','-c',vm.LIBVIRT_URI,'start']:
            assert cmd[4] == UUID
            if m.fail == 'start': raise vm.KVMError('injected start failure')
            m.running = True
        else: raise AssertionError(cmd)
    monkeypatch.setattr(vm,'run',run)
    return m


def test_native_gate(native, monkeypatch):
    monkeypatch.setattr(vm,'NATIVE_CUTOVER_ENABLED',False)
    with pytest.raises(vm.KVMError,match='not active'): vm.cmd_reinstall(native.args)
    with pytest.raises(vm.KVMError,match='not active'): vm.maintenance_target('web')
    assert not native.cmds


def test_native_reinstall_preserves_xml_capacity_and_extra_data(native):
    m = native
    xml = ET.tostring(m.root)
    policy_before = m.policy_path.read_bytes()
    old_yaml = m.definition.read_bytes()
    assert vm.cmd_reinstall(m.args) == 0
    assert ET.tostring(m.root) == xml
    assert m.disk.read_bytes() == b'new system disk'
    assert m.data.read_bytes() == b'customer data'
    assert m.seed.read_bytes() == b'new seed'
    assert m.policy_path.read_bytes() == policy_before and m.definition.read_bytes() == old_yaml
    updated = json.loads(m.state_path.read_text())
    assert updated['uuid'] == UUID and updated['instance_id'] != m.state['instance_id']
    assert yaml.safe_load((m.cloud/'meta-data').read_text())['instance-id'] == updated['instance_id']
    assert yaml.safe_load((m.cloud/'network-config').read_text()) == vm.provisioning_network_data(m.policy, MAC)
    assert m.auto and not m.running
    assert ['qemu-img','resize',next(c[-2] for c in m.cmds if c[:2]==['qemu-img','resize']),str(CAPACITY)] in m.cmds
    assert all('undefine' not in c and c[0] != 'virt-install' for c in m.cmds)
    assert not list(m.disk.parent.glob('.web-native-reinstall-*'))
    assert not list(m.cloud.parent.glob('.web-native-cloud-*'))


def test_force_stops_by_uuid_then_starts(native):
    m = native; m.running = True; m.args.force = True; m.args.no_start = False
    assert vm.cmd_reinstall(m.args) == 0
    assert m.running and m.auto
    assert [c[3] for c in m.cmds if c[0]=='virsh'] == ['destroy','autostart','autostart','start']


@pytest.mark.parametrize('kind', ['managed-save','running','wrong-uuid','wrong-image','disk-format','stale-instance','state-change'])
def test_preflight_refuses_without_mutation(native,monkeypatch,kind):
    m=native
    if kind=='managed-save': m.managed_save=True
    elif kind=='running': m.running=True
    elif kind=='wrong-uuid': m.root.find('uuid').text='aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
    elif kind=='wrong-image': m.args.os='ubuntu24.04'
    elif kind=='disk-format': m.root.find('./devices/disk/driver').set('type','raw')
    elif kind=='stale-instance': (m.cloud/'meta-data').write_text('instance-id: wrong\n')
    elif kind=='state-change': m.state_path.write_text(json.dumps({**m.state,'instance_id':'wrong'}))
    with pytest.raises(vm.KVMError): vm.cmd_reinstall(m.args)
    assert not m.cmds
    assert m.disk.read_bytes()==b'old system disk'


def test_dry_run_does_not_stage_or_mutate(native):
    m=native; m.args.dry_run=True
    assert vm.cmd_reinstall(m.args)==0
    assert not m.cmds and m.disk.read_bytes()==b'old system disk'
    assert not list(m.disk.parent.glob('.web-native-reinstall-*'))


def test_seed_failure_precedes_mutation(native):
    m=native; m.fail='seed'
    with pytest.raises(vm.KVMError,match='injected'): vm.cmd_reinstall(m.args)
    assert m.disk.read_bytes()==b'old system disk' and m.seed.read_bytes()==b'old seed'
    assert m.auto and not any(c[0]=='virsh' for c in m.cmds)
    assert not list(m.disk.parent.glob('.web-native-reinstall-*'))


@pytest.mark.parametrize('boundary',['disk-replace','cloud-replace','state-write','start'])
def test_recovery_copies_retained_and_retry_refused(native,monkeypatch,boundary):
    m=native
    old_state=m.state_path.read_bytes(); old_policy=m.policy_path.read_bytes()
    replace=vm.os.replace
    def fail_replace(src,dst):
        if (boundary=='disk-replace' and Path(dst)==m.disk or
                boundary=='cloud-replace' and Path(dst)==m.cloud):
            raise OSError('injected replace failure')
        return replace(src,dst)
    monkeypatch.setattr(vm.os,'replace',fail_replace)
    if boundary=='state-write':
        def fail_write(*args): raise OSError('injected state write failure')
        monkeypatch.setattr(vm,'replace_record_bytes',fail_write)
    if boundary=='start': m.args.no_start=False; m.fail='start'
    with pytest.raises((OSError,vm.KVMError),match='injected'): vm.cmd_reinstall(m.args)
    stage,=list(m.disk.parent.glob('.web-native-reinstall-*'))
    cloud_stage,=list(m.cloud.parent.glob('.web-native-cloud-*'))
    assert (stage/'original.qcow2').read_bytes()==b'old system disk'
    assert (stage/'state.json').read_bytes()==old_state and (stage/'provisioning.yaml').read_bytes()==old_policy
    assert (stage/'RECOVERY.txt').is_file()
    if boundary in {'cloud-replace','state-write','start'}:
        assert (cloud_stage/'original'/'seed.img').read_bytes()==b'old seed'
    else: assert m.seed.read_bytes()==b'old seed'
    if boundary!='start':
        assert not m.auto and not any(c[0]=='virsh' and c[3]=='start' for c in m.cmds)
    assert m.data.read_bytes()==b'customer data'
    with pytest.raises(vm.KVMError,match='Unresolved'): vm.cmd_reinstall(m.args)


def test_native_policy_update_only_changes_selected_field(native):
    m=native
    path,cfg=vm.maintenance_target('web')
    assert path==m.policy_path and cfg['network']['bridge']=='br1'
    cfg['cloud_init']['console_password']=True
    cfg['cloud_init']['ssh_port']=12345
    vm.save_lifecycle_policy(path,cfg,field='console_password')
    changed=vm.read_provisioning('web')
    assert changed['cloud_init']['console_password'] is True
    assert changed['cloud_init']['ssh_port']==m.policy['cloud_init']['ssh_port']
    assert changed['network']==m.policy['network'] and 'vm' not in changed


def test_native_delete_uses_uuid_and_removes_only_owned_files(native,monkeypatch):
    m=native; calls=[]
    monkeypatch.setattr(vm,'undefine_domain',lambda name,**kw:calls.append(name))
    args=vm.build_parser().parse_args(['delete','web','--yes'])
    assert vm.cmd_delete(args)==0
    assert calls==[UUID] and not m.disk.exists() and not m.cloud.exists()
    assert not m.policy_path.exists() and not m.state_path.exists()
    assert m.data.read_bytes()==b'customer data' and m.definition.exists()


def test_native_maintenance_apply_targets_uuid_and_saves_only_policy(native, monkeypatch):
    m=native; m.running=True; calls=[]
    monkeypatch.setattr(vm,'domain_macs',lambda name:{MAC})
    monkeypatch.setattr(vm,'check_domain_job',lambda name:None)
    monkeypatch.setattr(vm,'maintenance_guest_exec',lambda name,script,**kw:calls.append((name,kw)) or '')
    args=vm.build_parser().parse_args(['maintenance','apply','web','--profile','balanced','--yes'])
    before=m.definition.read_bytes()
    assert args.func(args)==0
    assert calls==[(UUID,{'mutate':True})]
    assert vm.read_provisioning('web')['cloud_init']['maintenance']['profile']=='balanced'
    assert m.definition.read_bytes()==before
    assert json.loads(m.state_path.read_text())==m.state


def test_native_reset_uses_policy_user_and_uuid(native,monkeypatch,tmp_path):
    m=native; m.running=True; calls=[]
    monkeypatch.setattr(vm,'domain_macs',lambda name:{MAC})
    monkeypatch.setattr(vm,'check_domain_job',lambda name:None)
    monkeypatch.setattr(vm,'output',lambda cmd: UUID if 'domuuid' in cmd else 'web')
    monkeypatch.setattr(vm,'password_agent_check',lambda *a:None)
    monkeypatch.setattr(vm,'password_guest_check',lambda *a,**kw:None)
    monkeypatch.setattr(vm,'deliver_password_credential',lambda *a,**kw:'test-hash')
    monkeypatch.setattr(vm,'maintenance_guest_exec',lambda *a,**kw:'')
    monkeypatch.setattr(vm,'virsh_reset_password',lambda *a:calls.append(a))
    args=vm.build_parser().parse_args(['reset-password','web','--password-file',str(tmp_path/'secret'),'--enable-console','--yes'])
    before=m.definition.read_bytes()
    assert args.func(args)==0
    assert calls[0][:3]==(UUID,'web',m.policy['cloud_init']['user'])
    assert vm.read_provisioning('web')['cloud_init']['console_password'] is True
    assert m.definition.read_bytes()==before


def test_native_clone_reads_policy_not_legacy_definition(native, monkeypatch, tmp_path):
    m=native
    # Source legacy YAML can be stale or absent. Source policy remains usable.
    m.definition.unlink()
    target=tmp_path/'target.yaml'
    target.write_text(yaml.safe_dump({'vm':{'name':'clone'},'storage':{'disk_gib':50},
                                     'network':{'mode':'bridge','bridge':'br1','mac':'52:54:00:ab:cd:99'},
                                     'cloud_init':{'ssh_authorized_keys':['ssh-ed25519 AAAATEST']}}))
    monkeypatch.setattr(vm,'resolve_definition_path',lambda args:(target,False))
    monkeypatch.setattr(vm,'ensure_dirs',lambda:None)
    monkeypatch.setattr(vm,'domain_exists',lambda name:name=='web')
    monkeypatch.setattr(vm,'verify_sysprep_compatibility',lambda *a:None)
    orig=vm.inherit_os_variant
    seen=[]
    def capture(cfg,name,source_config):
        seen.append(source_config)
        orig(cfg,name,source_config)
    monkeypatch.setattr(vm,'inherit_os_variant',capture)
    args=vm.build_parser().parse_args(['clone','web',str(target),'--dry-run'])
    assert args.func(args)==0
    assert seen[0]['cloud_init']['user']==m.policy['cloud_init']['user']
    assert seen[0]['network']['bridge']=='br1'
    assert seen[0]['vm']['uuid']==UUID


def test_pending_reinstall_blocks_other_native_operations(native):
    m=native
    (m.disk.parent/'.web-native-reinstall-incomplete').mkdir()
    with pytest.raises(vm.KVMError,match='Unresolved'): vm.maintenance_target('web')
    args=vm.build_parser().parse_args(['delete','web','--yes'])
    with pytest.raises(vm.KVMError,match='Unresolved'): args.func(args)
    assert m.disk.exists()


def test_clone_source_accepts_file_link_only_for_disk(native):
    disk = native.disk
    disk.symlink_to(disk.rename(disk.with_suffix('.original')))
    vm.native_lifecycle_context('web', native.state, clone_source=True)
    with pytest.raises(vm.KVMError, match='symlink'):
        vm.native_lifecycle_context('web', native.state)
    seed = native.seed
    seed.symlink_to(seed.rename(seed.with_suffix('.original')))
    with pytest.raises(vm.KVMError, match='owned cdrom'):
        vm.native_lifecycle_context('web', native.state, clone_source=True)
