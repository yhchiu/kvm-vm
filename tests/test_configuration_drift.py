"""Offline configuration drift tests. No VM commands are sent to a host."""
import contextlib
import copy
import importlib.util
from importlib.machinery import SourceFileLoader
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import yaml

loader = SourceFileLoader('drift_checker', str(Path(__file__).resolve().parents[1] / 'tools/kvm-vm-check'))
spec = importlib.util.spec_from_loader(loader.name, loader)
c = importlib.util.module_from_spec(spec)
loader.exec_module(c)

MAC = '52:54:00:12:34:56'
DISK = '/images/vm1.qcow2'
CFG = {'version': 1, 'vm': {'name': 'vm1', 'vcpus': 2, 'memory_mib': 4096, 'machine': 'q35', 'cpu': 'host-passthrough', 'autostart': True},
       'storage': {'disk_gib': 40, 'bus': 'virtio', 'cache': 'none', 'discard': 'unmap'},
       'network': {'mode': 'bridge', 'bridge': 'br0', 'mac': MAC, 'model': 'virtio',
                   'ipv4': {'method': 'static', 'address': '192.0.2.10/24'},
                   'ipv6': {'method': 'static', 'address': '2001:db8::10/64'}},
       'cloud_init': {'console_password': 'NOT-IN-REPORT'}}
XML = f'''<domain><name>vm1</name><uuid>uuid-1</uuid><memory unit="KiB">4194304</memory><currentMemory unit="MiB">4096</currentMemory><vcpu>2</vcpu><cpu mode="host-passthrough"/><os><type machine="pc-q35-9.2">hvm</type></os><devices>
<disk type="file" device="disk"><driver type="qcow2" cache="none" discard="unmap"/><source file="{DISK}"/><target dev="vda" bus="virtio"/><backingStore/></disk>
<disk type="file" device="cdrom"><source file="/seed.img"/><target dev="sda"/></disk>
<interface type="bridge"><mac address="{MAC}"/><source bridge="br0"/><model type="virtio"/></interface></devices></domain>'''
AGENT = {'return': [{'name': 'eth0', 'hardware-address': MAC.upper(), 'ip-addresses': [
    {'ip-address': '192.0.2.10', 'prefix': 24}, {'ip-address': '2001:0db8:0:0:0:0:0:10', 'prefix': 64},
    {'ip-address': 'fe80::abcd', 'prefix': 64}, {'ip-address': '2001:db8::20', 'prefix': 64}]},
    {'name': 'lo', 'ip-addresses': [{'ip-address': '127.0.0.1', 'prefix': 8}]}]}


def lookup(rows, field, scope='persistent'):
    return next(r for r in rows if r['field'] == field and r['scope'] == scope)


class DriftTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.cfg = copy.deepcopy(CFG)
        self.state = {'version': 1, 'managed_by': 'kvm-vm', 'name': 'vm1', 'disk': DISK,
                      'definition': str(self.directory / 'effective.yaml')}
        self.persistent = self.live = XML
        self.domstate = 'running'
        self.agent = AGENT
        self.capacity = 40 * 2**30
        self.names = ['vm1']
        self.calls = []
        self.save()

    def save(self):
        (self.directory / 'vm1.json').write_text(json.dumps(self.state))
        (self.directory / 'effective.yaml').write_text(yaml.safe_dump(self.cfg))

    def command(self, args, timeout=30):
        self.calls.append(args[3:])
        self.assertEqual(args[:3], ['virsh', '-c', 'qemu:///system'])
        cmd = args[3]
        if cmd == 'list': return '\n'.join(self.names)
        if cmd == 'domname': return 'vm1'
        if cmd == 'dumpxml': return self.persistent if '--inactive' in args else self.live
        if cmd == 'domstate': return self.domstate
        if cmd == 'dominfo': return 'Autostart:      enable\n'
        if cmd == 'domblkinfo':
            self.assertEqual(args[-1], 'vda')
            if self.capacity is None: raise RuntimeError('unavailable')
            return f'Capacity: {self.capacity}\nAllocation: 1\nPhysical: 2\n'
        if cmd == 'qemu-agent-command':
            self.assertEqual(json.loads(args[5]), {'execute': 'guest-network-get-interfaces'})
            if self.agent is None: raise RuntimeError('not connected')
            return json.dumps(self.agent)
        self.fail('Unexpected command: ' + repr(args))

    def audit(self, *args):
        output = io.StringIO()
        with patch.object(c.shutil, 'which', return_value='/bin/mock'), patch.object(c, 'run', side_effect=self.command), contextlib.redirect_stdout(output):
            rc = c.main(['--drift', '--state-dir', str(self.directory), '--json', *args])
        self.assertNotIn('NOT-IN-REPORT', output.getvalue())
        result = json.loads(output.getvalue())
        self.assertEqual(rc, result['exit_code'])
        return rc, result

    def rows(self, *args):
        rc, report = self.audit(*args)
        return rc, report['vms'][0]['drift']

    def test_matching_dual_stack_and_alias(self):
        rc, rows = self.rows('--strict')
        self.assertEqual(rc, 0)
        self.assertTrue(all(r['status'] == 'MATCH' for r in rows))
        self.assertEqual(lookup(rows, 'network.ipv6', 'guest-runtime')['observed'], ['2001:db8::10/64', '2001:db8::20/64'])
        self.assertEqual(lookup(rows, 'storage.disk_capacity_bytes', 'live')['observed'], 40*2**30)

    def test_live_vcpu_and_persistent_memory_drift(self):
        self.live = XML.replace('<vcpu>2', '<vcpu current="4">4').replace('<currentMemory unit="MiB">4096', '<currentMemory unit="MiB">2048')
        self.persistent = XML.replace('<memory unit="KiB">4194304', '<memory unit="MiB">8192')
        rc, rows = self.rows()
        self.assertEqual(rc, 1)
        self.assertEqual(lookup(rows, 'vm.vcpus', 'live')['status'], 'MISMATCH')
        self.assertEqual(lookup(rows, 'vm.vcpus')['status'], 'MATCH')
        self.assertEqual(lookup(rows, 'vm.memory_mib')['status'], 'MISMATCH')
        self.assertFalse(any(r['scope'] == 'live' and r['field'] == 'vm.current_memory_mib' for r in rows))

    def test_max_vcpu_and_persistent_current_memory(self):
        self.persistent = XML.replace('<vcpu>2', '<vcpu current="2">4').replace('<currentMemory unit="MiB">4096', '<currentMemory unit="MiB">2048')
        rc, rows = self.rows()
        self.assertEqual(rc, 1)
        self.assertEqual(lookup(rows, 'vm.max_vcpus')['status'], 'MISMATCH')
        self.assertEqual(lookup(rows, 'vm.current_memory_mib')['status'], 'MISMATCH')

    def test_disk_resize_capacity_not_allocation(self):
        self.capacity = 80 * 2**30
        rc, rows = self.rows()
        self.assertEqual(rc, 1)
        self.assertEqual(lookup(rows, 'storage.disk_capacity_bytes', 'live')['status'], 'MISMATCH')

    def test_snapshot_backing_chain(self):
        self.live = self.persistent = XML.replace(f'<source file="{DISK}"/>', '<source file="/snapshot.qcow2"/>').replace('<backingStore/>', f'<backingStore type="file"><source file="{DISK}"/><backingStore/></backingStore>')
        rc, rows = self.rows('--strict')
        self.assertEqual(rc, 0)
        self.assertEqual(lookup(rows, 'storage.system_disk')['status'], 'MATCH')

    def test_disk_replaced_and_ambiguous(self):
        self.live = self.persistent = XML.replace(DISK, '/unrelated.qcow2')
        rc, rows = self.rows()
        self.assertEqual(rc, 1)
        self.assertEqual(lookup(rows, 'storage.system_disk')['status'], 'MISMATCH')
        self.assertEqual(lookup(rows, 'storage.disk_capacity_bytes', 'live')['status'], 'UNKNOWN')
        self.assertFalse(any(cmd[0] == 'domblkinfo' for cmd in self.calls))
        self.live = self.persistent = self.persistent.replace('<backingStore/>', '')
        rc, rows = self.rows('--strict')
        self.assertEqual(rc, 3)
        self.assertEqual(lookup(rows, 'storage.system_disk')['status'], 'UNKNOWN')

    def test_bridge_macvtap_and_nat(self):
        self.cfg['network'].update(mode='macvtap', parent='eno1')
        self.save()
        self.live = self.persistent = XML.replace('type="bridge"', 'type="direct"').replace('bridge="br0"', 'dev="eno1" mode="bridge"')
        self.assertEqual(self.rows('--strict')[0], 0)
        self.live = self.live.replace('dev="eno1"', 'dev="eno2"')
        rc, rows = self.rows()
        self.assertEqual(rc, 1)
        self.assertEqual(lookup(rows, 'network.parent', 'live')['status'], 'MISMATCH')
        self.cfg['network'].update(mode='nat', libvirt_network='default', ipv4={'method': 'dhcp'}, ipv6={'method': 'disabled'})
        self.save()
        self.live = self.persistent = XML.replace('type="bridge"', 'type="network"').replace('bridge="br0"', 'network="default"')
        rc, rows = self.rows('--strict')
        self.assertEqual(rc, 0)
        self.assertEqual(lookup(rows, 'network.ipv4', 'guest-runtime')['status'], 'DHCP')
        self.assertEqual(lookup(rows, 'network.ipv6', 'guest-runtime')['status'], 'SKIPPED')

    def test_prefix_change_is_drift(self):
        self.cfg['network']['ipv6']['address'] = '2001:db8::10/48'
        self.save()
        rc, rows = self.rows()
        self.assertEqual(rc, 1)
        self.assertEqual(lookup(rows, 'network.ipv6', 'guest-runtime')['status'], 'MISMATCH')

    def test_other_nic_not_used(self):
        self.live = XML.replace(MAC, '52:54:00:00:00:01')
        rc, rows = self.rows()
        self.assertEqual(rc, 1)
        self.assertEqual(lookup(rows, 'network.mac', 'live')['status'], 'MISMATCH')
        self.assertEqual(lookup(rows, 'network.ipv4', 'guest-runtime')['status'], 'UNKNOWN')
        self.assertFalse(any(cmd[0] == 'qemu-agent-command' for cmd in self.calls))

    def test_guest_unavailable_and_offline(self):
        self.agent = None
        self.assertEqual(self.rows()[0], 0)
        self.assertEqual(self.rows('--strict')[0], 3)
        self.domstate = 'shut off'
        self.calls.clear()
        rc, rows = self.rows('--strict')
        self.assertEqual(rc, 3)
        self.assertFalse(any(r['scope'] == 'live' for r in rows))
        self.assertEqual(lookup(rows, 'network.ipv4', 'guest-runtime')['status'], 'UNKNOWN')
        self.assertFalse(any(cmd[0] == 'qemu-agent-command' for cmd in self.calls))

    def test_no_guest_and_capacity_unknown(self):
        self.capacity = None
        rc, rows = self.rows('--strict', '--no-guest')
        self.assertEqual(rc, 3)
        self.assertEqual(lookup(rows, 'storage.disk_capacity_bytes', 'live')['status'], 'UNKNOWN')
        self.assertFalse(any(cmd[0] == 'qemu-agent-command' for cmd in self.calls))

    def test_no_static_address_and_bad_response(self):
        self.agent = {'return': [{'hardware-address': MAC, 'ip-addresses': []}]}
        rc, rows = self.rows()
        self.assertEqual(rc, 1)
        self.assertEqual(lookup(rows, 'network.ipv4', 'guest-runtime')['observed'], [])
        self.agent = {'return': [{'hardware-address': MAC}, {'hardware-address': MAC}]}
        self.assertEqual(self.rows('--strict')[0], 3)

    def test_missing_domain_unmanaged_and_uuid_selection(self):
        self.names = ['other']
        rc, report = self.audit()
        self.assertEqual(rc, 1)
        self.assertFalse(report['vms'][0]['managed'])
        self.assertEqual(report['vms'][1]['drift'][0]['field'], 'domain.exists')
        self.names = ['vm1', 'other']
        rc, report = self.audit('uuid-1', 'vm1')
        self.assertEqual(rc, 0)
        self.assertEqual(len(report['vms']), 1)

    def test_missing_yaml_and_no_secret_leak(self):
        (self.directory / 'effective.yaml').write_text('cloud_init: [NOT-IN-REPORT')
        rc, report = self.audit()
        self.assertEqual(rc, 2)
        self.assertEqual(len(report['errors']), 1)

    def test_unmanaged_only_strict(self):
        (self.directory / 'vm1.json').unlink()
        rc, report = self.audit('--strict')
        self.assertEqual(rc, 3)
        self.assertFalse(report['vms'][0]['managed'])
        self.assertEqual(self.calls, [['list', '--all', '--name']])

    def test_invalid_combinations(self):
        for options in (['--drift', '--guest-trim'], ['--drift', '--watch', '3'], ['--drift', '--disk', 'vda'], ['--no-guest']):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
                c.main(options)
            self.assertEqual(exc.exception.code, 2)

    def test_core_environment_does_not_override_saved_definition(self):
        with patch.dict(c.os.environ, {'KVM_VM_VCPUS': '8', 'KVM_VM_NAME': 'different', 'KVM_VM_IPV4': '192.0.2.20/24'}):
            self.assertEqual(self.rows('--strict')[0], 0)

    def test_host_model_expansion_and_pinned_machine(self):
        self.cfg['vm']['cpu'] = 'host-model'
        self.cfg['vm']['machine'] = 'pc-q35-9.1'
        self.save()
        self.persistent = XML.replace('host-passthrough', 'host-model')
        self.live = XML.replace('host-passthrough', 'custom')
        rc, rows = self.rows()
        self.assertEqual(rc, 1)
        self.assertEqual(lookup(rows, 'vm.machine')['status'], 'MISMATCH')
        self.assertEqual(lookup(rows, 'vm.cpu', 'live')['status'], 'SKIPPED')


if __name__ == '__main__':
    unittest.main()
