"""Offline companion and media recovery tests."""
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
import pytest

loader = importlib.machinery.SourceFileLoader('guest_ip_tool', str(Path(__file__).resolve().parents[1] / 'tools/kvm-vm-ip'))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)
c = m.core


def cfg():
    return {'vm': {'name': 'web01'}, 'network': {'mode': 'bridge', 'bridge': 'br0', 'mac': '52:54:00:12:34:56',
        'ipv4': {'method': 'static', 'address': '192.0.2.10/24', 'gateway': '192.0.2.1', 'dns': ['192.0.2.53']},
        'ipv6': {'method': 'static', 'address': '2001:db8::10/64', 'gateway': 'fe80::1', 'dns': ['2001:db8::53']}}}


def args(*opts):
    return m.parser().parse_args(['set', 'web01', *opts])


def test_dual_stack():
    original = cfg()
    desired, changes = m.desired_definition(original, args('--ipv6', '2001:db8::20/64'))
    assert set(changes) == {'ipv6'}
    assert desired['network']['ipv4'] == original['network']['ipv4']
    assert changes['ipv6']['gateway'] == 'fe80::1'
    data = c.cloud_network_data(desired)['ethernets']['eth0']
    assert data['addresses'] == ['192.0.2.10/24', '2001:db8::20/64']
    assert data['nameservers']['addresses'] == ['192.0.2.53', '2001:db8::53']
    assert desired['network']['ipv4']['dns'] == ['192.0.2.53']


@pytest.mark.parametrize('opts', [[], ['--ipv4','192.0.2.20'], ['--ipv4','2001:db8::1/64'],
    ['--ipv6','192.0.2.20/24'], ['--ipv6','fe80::1/64'], ['--ipv6','::/64'],
    ['--gateway6','192.0.2.1'], ['--ipv4','192.0.2.0/24'], ['--dns6','192.0.2.53'],
    ['--ipv4','dhcp','--gateway4','192.0.2.1'], ['--gateway4','none']])
def test_invalid(opts):
    with pytest.raises(m.Error):
        m.desired_definition(cfg(), args(*opts))


def test_dhcp():
    desired, changes = m.desired_definition(cfg(), args('--ipv4','dhcp'))
    assert changes == {'ipv4': {'method': 'dhcp'}}
    assert desired['network']['ipv6'] == cfg()['network']['ipv6']


def domain(seed, attached=True, disk=None):
    source = f'<source file="{seed}"/>' if attached else ''
    root = ET.fromstring(f'<domain><uuid>12345678-1234-4234-8234-123456789abc</uuid><devices><interface type="bridge"><mac address="52:54:00:12:34:56"/><source bridge="br0"/></interface><disk device="cdrom">{source}<target dev="sda"/><readonly/></disk></devices></domain>')
    if disk is not None:
        element = ET.SubElement(root.find('devices'), 'disk', device='disk', type='file')
        ET.SubElement(element, 'source', file=str(disk))
    return root


def test_index_only_ejected_media(tmp_path):
    seed = tmp_path / 'seed.img'
    root = domain(seed, attached=False)
    disk = root.find('./devices/disk')
    disk.set('type', 'file')
    source = ET.SubElement(disk, 'source', index='15')
    assert m.live_seed_empty(root, 'sda', seed)
    source.set('file', str(tmp_path / 'other.iso'))
    with pytest.raises(m.Error, match='Unexpected live CD-ROM source'):
        m.live_seed_empty(root, 'sda', seed)


@pytest.mark.parametrize('fail', [False, True])
def test_live_seed(tmp_path, monkeypatch, fail):
    seed = tmp_path / 'seed.img'; seed.write_text('old image')
    config = tmp_path / 'network-config'; config.write_text('old config')
    (tmp_path / 'user-data').write_text('#cloud-config\n')
    (tmp_path / 'meta-data').write_text('instance-id: original\n')
    monkeypatch.setattr(c, 'restore_selinux', lambda _: None)
    def generate(out, user, meta, network):
        assert user.read_text() == '#cloud-config\n'
        assert meta.read_text() == 'instance-id: original\n'
        out.write_text('new image')
    monkeypatch.setattr(c, 'create_cloud_seed', generate)
    attached = True
    def media(name, dev, *opts):
        nonlocal attached
        if opts[0] == '--eject':
            assert attached
            attached = False
        else:
            assert not attached
            if fail and seed.read_text() == 'new image':
                raise m.Error('injected media failure')
            attached = True
    monkeypatch.setattr(m, 'media', media)
    monkeypatch.setattr(m, 'xml', lambda name: domain(seed, attached))
    stage = m.stage_seed(tmp_path, cfg())
    assert seed.read_text() == 'old image'
    if fail:
        with pytest.raises(m.Error, match='original media restored'):
            m.install_seed('web01', tmp_path, 'sda', stage, True)
        assert seed.read_text() == 'old image'
        assert config.read_text() == 'old config'
    else:
        m.install_seed('web01', tmp_path, 'sda', stage, True)
        assert seed.read_text() == 'new image'
    assert attached
    assert (tmp_path / 'meta-data').read_text() == 'instance-id: original\n'


def guest(monkeypatch, changes):
    monkeypatch.setattr(sys, 'argv', ['guest', json.dumps({'mac':cfg()['network']['mac'], 'changes':changes, 'apply':False})])
    ns = {}
    exec(m.GUEST_SCRIPT.rsplit('\ntry:\n    main()', 1)[0], ns)
    ns['nic'] = 'eth0'
    return ns


def test_guest_default_gateway_on_bound_nic(monkeypatch):
    ns = guest(monkeypatch, {})
    gateway = '2001:db8::1'
    explicit = {'dev': 'eth0', 'gateway': gateway}
    ra = {'dev': 'eth0', 'gateway': 'fe80::1'}
    assert ns['has_gateway']([explicit], gateway)
    assert ns['has_gateway']([{'nexthops': [ra, explicit]}], gateway)
    assert not ns['has_gateway']([{'nexthops': [ra, dict(explicit, dev='eth1')]}], gateway)


def test_netplan(tmp_path, monkeypatch):
    path = tmp_path / 'etc/netplan/50-cloud-init.yaml'; path.parent.mkdir(parents=True)
    path.write_text('network:\n  version: 2\n  ethernets:\n    eth0:\n      accept-ra: true\n      addresses: [192.0.2.10/24, "2001:db8::10/64"]\n')
    _, changes = m.desired_definition(cfg(), args('--ipv6','2001:db8::20/64'))
    ns = guest(monkeypatch, changes)
    ns['Path'] = lambda p: tmp_path / p.lstrip('/')
    _, _, text = ns['netplan_plan']()
    eth = m.yaml.safe_load(text)['network']['ethernets']['eth0']
    assert eth['addresses'] == ['192.0.2.10/24','2001:db8::20/64']
    assert eth['accept-ra'] is True
    (path.parent / '99-extra.yaml').touch()
    with pytest.raises(RuntimeError, match='single cloud-init'):
        ns['netplan_plan']()


def test_ifupdown(tmp_path, monkeypatch):
    path = tmp_path / 'etc/network/interfaces.d/50-cloud-init'; path.parent.mkdir(parents=True)
    (path.parent.parent / 'interfaces').write_text('source /etc/network/interfaces.d/*\n')
    path.write_text('auto eth0\niface eth0 inet static\n    address 192.0.2.10/24\n\niface eth0 inet6 static\n    address 2001:db8::10/64\n    accept_ra 1\n')
    _, changes = m.desired_definition(cfg(), args('--ipv6','2001:db8::20/64'))
    ns = guest(monkeypatch, changes)
    ns['Path'] = lambda p: tmp_path / p.lstrip('/')
    ns['run'] = lambda *a: 'eth0'
    _, _, new = ns['ifupdown_plan']()
    assert 'address 192.0.2.10/24' in new
    assert 'address 2001:db8::20/64' in new
    assert 'accept_ra 1' in new
    assert 'address 2001:db8::10/64' not in new


def test_nm(monkeypatch):
    _, changes = m.desired_definition(cfg(), args('--ipv6','2001:db8::20/64'))
    ns = guest(monkeypatch, changes)
    def run(*a):
        if a[1] == '-t':
            return 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa:eth0'
        return {'connection.type':'802-3-ethernet','ipv6.method':'auto','ipv6.addresses':'2001:db8::10/64'}.get(a[2], '')
    ns['run'] = run
    _, old, new = ns['nm_plan']()
    assert new['ipv6.method'] == 'auto'
    assert new['ipv6.addresses'] == '2001:db8::20/64'
    assert all(k.startswith('ipv6.') for k in new)
    assert old['ipv6.addresses'] == '2001:db8::10/64'


def test_config_only(tmp_path, monkeypatch):
    path = tmp_path / 'definition.yaml'; path.write_text(m.yaml.safe_dump(cfg()))
    monkeypatch.setattr(c, 'STATE_DIR', tmp_path)
    monkeypatch.setattr(m, 'target', lambda name: (path, m.yaml.safe_load(path.read_text())))
    monkeypatch.setattr(c, 'domain_state', lambda name: 'shut off')
    disk = tmp_path / 'web01.qcow2'
    disk.touch()
    monkeypatch.setattr(c, 'VM_DIR', tmp_path)
    monkeypatch.setattr(c, 'load_state', lambda name: {'disk': str(disk)})
    monkeypatch.setattr(m, 'xml', lambda *a: domain(tmp_path / 'seed.img', disk=disk))
    for name in ('check_recovery_metadata','check_disk_jobs','check_local_ip_conflicts'):
        monkeypatch.setattr(c, name, lambda *a: None)
    monkeypatch.setattr(m, 'agent', lambda *a, **kw: pytest.fail('guest contacted'))
    assert m.change(args('--ipv4','192.0.2.20/24','--config-only','--no-seed-update','--dry-run')) == 0
    assert m.yaml.safe_load(path.read_text()) == cfg()
    assert m.change(args('--ipv4','192.0.2.20/24','--config-only','--no-seed-update','--yes')) == 0
    assert m.yaml.safe_load(path.read_text())['network']['ipv4']['address'] == '192.0.2.20/24'
    assert not (tmp_path / '.lifecycle-lock').exists()
