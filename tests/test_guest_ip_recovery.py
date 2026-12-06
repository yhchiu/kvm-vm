"""Phase 9.4: real host files and process death, simulated libvirt/QGA."""
import copy
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from types import SimpleNamespace
import uuid

import pytest

from test_guest_ip_tool import m, c, cfg, args, domain, guest
from test_native_companions import nat, forward


@pytest.fixture
def lab(tmp_path, monkeypatch):
    path = tmp_path / 'definition.yaml'
    path.write_text(m.yaml.safe_dump(cfg()))
    cloud = tmp_path / 'cloud' / 'web01'
    cloud.mkdir(parents=True, exist_ok=True)
    seed = cloud / 'seed.img'
    seed.write_text('original image')
    (cloud / 'network-config').write_text(m.yaml.safe_dump(c.cloud_network_data(cfg())))
    (cloud / 'user-data').write_text('#cloud-config\n')
    (cloud / 'meta-data').write_text('instance-id: original\n')
    disk = tmp_path / 'web01.qcow2'
    disk.touch()
    monkeypatch.setattr(c, 'VM_DIR', tmp_path)
    state = {'disk': str(disk), 'managed_by': 'kvm-vm', 'name': 'web01', 'version': 1,
             'definition': str(path), 'seed': str(seed), 'instance_id': 'original'}
    (tmp_path / 'web01.json').write_text(json.dumps(state))
    monkeypatch.setattr(c, 'STATE_DIR', tmp_path)
    monkeypatch.setattr(c, 'CLOUD_DIR', cloud.parent)
    monkeypatch.setattr(m, 'target', lambda name: (path, m.yaml.safe_load(path.read_text())))
    monkeypatch.setattr(c, 'domain_state', lambda name: 'running')
    for method in ('check_recovery_metadata', 'check_disk_jobs', 'check_local_ip_conflicts', 'require_cloud_seed_generator', 'restore_selinux'):
        monkeypatch.setattr(c, method, lambda *a, **kw: None)
    def generate(out, user, meta, network):
        out.write_text('seed: ' + network.read_text())
    monkeypatch.setattr(c, 'create_cloud_seed', generate)
    data = SimpleNamespace(path=path, cloud=cloud, seed=seed, state=state, attached=True,
                           guest=copy.deepcopy(m.ip_policy(cfg())), events=[], claimed=set(), fail=None)
    def fake_xml(name, inactive=False):
        return domain(seed, attached=inactive or data.attached, disk=disk)
    monkeypatch.setattr(m, 'xml', fake_xml)
    def fake_media(name, target, *opts):
        assert name == '12345678-1234-4234-8234-123456789abc'
        if opts[0] == '--eject':
            assert data.attached
            data.attached = False
        else:
            assert not data.attached
            if data.fail == 'insert':
                data.fail = None
                raise m.Error('injected insert failure')
            data.attached = True
    monkeypatch.setattr(m, 'media', fake_media)
    def fake_agent(name, mac, changes=None, apply=False, *, token=None, fence=False, preserve=()):
        assert name == '12345678-1234-4234-8234-123456789abc'
        if fence:
            data.events.append(('fence', token))
            if data.fail == 'busy':
                raise m.Error('Guest operation still running')
            data.claimed.add(token)
            return {'fenced': True}
        if not apply:
            return {'backend': 'netplan', 'addresses': []}
        assert token not in data.claimed
        record = m.journal_load('web01')
        assert record['phase'] == 'GUEST_APPLYING' and record['token'] == token
        data.claimed.add(token)
        data.events.append(('apply', token))
        data.guest.update(copy.deepcopy(changes))
        if data.fail == 'interrupt':
            raise KeyboardInterrupt()
        if data.fail == 'timeout':
            raise subprocess.TimeoutExpired('guest-exec', 180)
        if data.fail == 'kill':
            os.kill(os.getpid(), signal.SIGKILL)
        if data.fail == 'term':
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            os.kill(os.getpid(), signal.SIGTERM)
        return {'addresses': [v['address'] for v in data.guest.values() if v['method'] == 'static']}
    monkeypatch.setattr(m, 'agent', fake_agent)
    return data


def set_ip(*flags):
    return m.change(args('--ipv4', '192.0.2.20/24', '--yes', *flags))


def recover(*flags):
    return m.recover_ip_operation(m.parser().parse_args(['recover', 'web01', *flags]))


def pending():
    return m.journal_load('web01')


def assert_converged(lab, addr, *, seed=True, guest=True):
    assert m.yaml.safe_load(lab.path.read_text())['network']['ipv4']['address'] == addr
    if guest:
        assert lab.guest['ipv4']['address'] == addr
    if seed:
        assert addr in (lab.cloud / 'network-config').read_text()
        assert addr in lab.seed.read_text()
        assert lab.attached
    assert (lab.cloud / 'meta-data').read_text() == 'instance-id: original\n'
    assert (lab.cloud / 'user-data').read_text() == '#cloud-config\n'
    assert not m.journal_path('web01').exists()
    assert not list(lab.cloud.glob('.ip-seed-*'))
    assert not (c.STATE_DIR / '.lifecycle-lock').exists()


def test_success_and_dry_run(lab):
    assert m.change(args('--ipv4', '192.0.2.20/24', '--dry-run')) == 0
    assert not m.journal_path('web01').exists()
    assert set_ip() == 0
    assert_converged(lab, '192.0.2.20/24')


@pytest.mark.parametrize('failure,exc', [('interrupt', KeyboardInterrupt), ('timeout', subprocess.TimeoutExpired)])
@pytest.mark.parametrize('action,expected', [('--resume', '192.0.2.20/24'), ('--rollback', '192.0.2.10/24')])
def test_guest_mutated_then_interrupted(lab, failure, exc, action, expected):
    lab.fail = failure
    with pytest.raises(exc):
        set_ip()
    record = pending()
    assert record['phase'] == 'GUEST_APPLYING'
    assert lab.guest['ipv4']['address'] == '192.0.2.20/24'
    assert '192.0.2.10/24' in lab.path.read_text()
    assert lab.seed.read_text() == 'original image'
    assert not (c.STATE_DIR / '.lifecycle-lock').exists()
    with pytest.raises(m.Error, match='Pending IP operation'):
        set_ip()
    lab.fail = 'busy'
    with pytest.raises(m.Error, match='still running'):
        recover(action, '--yes')
    assert pending()['token'] == record['token']
    lab.fail = None
    assert recover(action, '--yes') == 0
    assert ('fence', record['token']) in lab.events
    assert lab.events[-1][0] == 'apply' and lab.events[-1][1] != record['token']
    assert_converged(lab, expected)


def test_policy_write_failure(lab, monkeypatch):
    save = c.save_network_policy
    def fail(*a):
        raise OSError('injected ENOSPC')
    monkeypatch.setattr(c, 'save_network_policy', fail)
    with pytest.raises(OSError):
        set_ip()
    assert pending()['phase'] == 'GUEST_APPLIED'
    monkeypatch.setattr(c, 'save_network_policy', save)
    assert recover('--resume', '--yes') == 0
    assert_converged(lab, '192.0.2.20/24')


def test_seed_insert_failure_then_rollback(lab):
    lab.fail = 'insert'
    with pytest.raises(m.Error, match='original media restored'):
        set_ip()
    assert pending()['phase'] == 'POLICY_SAVED'
    assert '192.0.2.20/24' in lab.path.read_text()
    assert lab.seed.read_text() == 'original image'
    assert recover('--rollback', '--yes') == 0
    assert_converged(lab, '192.0.2.10/24')


def test_recovery_of_ejected_media(lab, monkeypatch):
    install = m.install_seed
    def interrupt(name, directory, dev, stage, running):
        lab.attached = False
        os.replace(stage / 'seed.img', lab.seed)
        raise KeyboardInterrupt()
    monkeypatch.setattr(m, 'install_seed', interrupt)
    with pytest.raises(KeyboardInterrupt):
        set_ip()
    assert pending()['phase'] == 'POLICY_SAVED'
    assert not lab.attached
    monkeypatch.setattr(m, 'install_seed', install)
    assert recover('--resume', '--yes') == 0
    assert_converged(lab, '192.0.2.20/24')


def test_recovery_refuses_unrelated_edit_and_changed_uuid(lab, monkeypatch):
    lab.fail = 'interrupt'
    with pytest.raises(KeyboardInterrupt):
        set_ip()
    original = lab.path.read_bytes()
    data = m.yaml.safe_load(original)
    data['network']['bridge'] = 'br9'
    lab.path.write_text(m.yaml.safe_dump(data))
    with pytest.raises(m.Error):
        recover('--resume', '--yes')
    lab.path.write_bytes(original)
    original_xml = m.xml
    def changed(*a):
        root = original_xml(*a)
        root.find('uuid').text = str(uuid.uuid4())
        return root
    monkeypatch.setattr(m, 'xml', changed)
    with pytest.raises(m.Error):
        recover('--resume', '--yes')
    assert pending()['phase'] == 'GUEST_APPLYING'


def test_live_system_disk_must_match_before_guest_dispatch(lab, monkeypatch):
    original_xml = m.xml

    def changed(name, inactive=False):
        root = original_xml(name, inactive)
        if not inactive:
            root.find("./devices/disk[@device='disk']/source").set('file', str(lab.cloud / 'other.qcow2'))
        return root

    monkeypatch.setattr(m, 'xml', changed)
    with pytest.raises(m.Error, match='verify owned disk'):
        set_ip('--no-seed-update')
    assert not lab.events
    assert not m.journal_path('web01').exists()


def test_changed_cloud_inputs_refused(lab):
    lab.fail = 'interrupt'
    with pytest.raises(KeyboardInterrupt):
        set_ip()
    (lab.cloud / 'user-data').write_text('changed')
    with pytest.raises(m.Error, match='Cloud-init inputs changed'):
        recover('--resume', '--yes')
    assert pending()['phase'] == 'GUEST_APPLYING'


def test_config_only_recovery_never_contacts_guest(lab, monkeypatch):
    monkeypatch.setattr(m, 'agent', lambda *a, **kw: pytest.fail('guest contacted'))
    save = c.save_network_policy
    monkeypatch.setattr(c, 'save_network_policy', lambda *a: (_ for _ in ()).throw(OSError('write failure')))
    with pytest.raises(OSError):
        set_ip('--config-only', '--no-seed-update')
    assert pending()['config_only'] and not pending()['seed_update']
    monkeypatch.setattr(c, 'save_network_policy', save)
    assert recover('--resume', '--yes') == 0
    assert lab.seed.read_text() == 'original image'
    assert_converged(lab, '192.0.2.20/24', seed=False, guest=False)


def test_block_other_managed_writes(lab, monkeypatch):
    lab.fail = 'interrupt'
    with pytest.raises(KeyboardInterrupt):
        set_ip()
    @c.lifecycle_exclusive
    def mutation(_):
        pytest.fail('pending operation allowed a mutation')
    with pytest.raises(c.KVMError, match='Pending IP operation'):
        mutation(None)
    for tool, lock, error in [(nat, nat.nat_ip_lock, nat.NatIpError), (forward, forward.forward_lock, forward.ForwardError)]:
        monkeypatch.setattr(tool, 'state_dir', lambda: c.STATE_DIR)
        with pytest.raises(error, match='Pending IP operation'):
            with lock():
                pytest.fail('pending operation allowed companion mutation')
    assert not (c.STATE_DIR / '.lifecycle-lock').exists()


@pytest.mark.parametrize('failure,signum', [('kill', signal.SIGKILL), ('term', signal.SIGTERM)])
def test_process_death_leaves_persistent_journal_and_lock(lab, failure, signum):
    # A fresh interpreter avoids fork() in a multithreaded test runner. The
    # child rebuilds the same file-backed lab, then terminates during apply.
    script = """
import sys
from pathlib import Path
import pytest
import test_guest_ip_recovery as test
lab = test.lab.__wrapped__(Path(sys.argv[1]), pytest.MonkeyPatch())
lab.fail = sys.argv[2]
test.set_ip()
"""
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parent))
    proc = subprocess.Popen([sys.executable, '-c', script, str(c.STATE_DIR), failure], env=env)
    try:
        assert proc.wait(timeout=20) == -signum
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    pid = proc.pid
    record = pending()
    assert record['phase'] == 'GUEST_APPLYING'
    lock = c.STATE_DIR / '.lifecycle-lock'
    assert str(pid) in (lock / 'owner').read_text()
    with pytest.raises(m.Error, match='lifecycle operation'):
        recover('--resume', '--yes')
    # Operator has confirmed the process is dead; remove only its stale lock.
    (lock / 'owner').unlink()
    lock.rmdir()
    lab.fail = None
    assert recover('--resume', '--yes') == 0
    assert_converged(lab, '192.0.2.20/24')


def test_guest_token_fence_rejects_delayed_apply(tmp_path, monkeypatch):
    ns = guest(monkeypatch, {})
    # Use real local marker files, simulate a root-owned guest backup directory
    # even when the offline suite runs as an unprivileged test user.
    class GuestPath(type(Path())):
        def stat(self, *a, **kw):
            info = super().stat(*a, **kw)
            return SimpleNamespace(st_uid=0, st_mode=info.st_mode)
    ns['Path'] = lambda p: GuestPath(tmp_path / p.lstrip('/'))
    token = str(uuid.uuid4())
    ns['request'].update(token=token, fence=True)
    ns['claim_token']()
    ns['claim_token']()  # repeat fence is safe
    ns['request']['fence'] = False
    with pytest.raises(RuntimeError, match='already claimed or fenced'):
        ns['claim_token']()
    ns['request']['token'] = str(uuid.uuid4())
    ns['claim_token']()  # new attempt is allowed once
    assert ns['backup_directory']().name == 'network-' + ns['request']['token']
    with pytest.raises(RuntimeError, match='already claimed or fenced'):
        ns['claim_token']()


def test_invalid_journal_blocks_writes(lab):
    journal = m.journal_path('web01')
    journal.parent.mkdir(mode=0o700)
    journal.write_text('not json')
    journal.chmod(0o600)
    with pytest.raises(c.KVMError, match='Pending IP operation'):
        set_ip()
    with pytest.raises(m.Error, match="Invalid IP operation journal"):
        recover('--resume', '--yes')
    assert journal.read_text() == 'not json'


@pytest.mark.parametrize('field,bad_value', [
    ('policy_path', None),
    ('state_fingerprint', 'incomplete'),
    ('config_fingerprint', 123),
    ('seed_inputs', {}),
    ('version', True),
])
def test_inspection_rejects_incomplete_journal(lab, field, bad_value):
    lab.fail = 'interrupt'
    with pytest.raises(KeyboardInterrupt):
        set_ip()
    record = pending()
    record[field] = bad_value
    m.journal_write('web01', record)
    before = m.journal_path('web01').read_bytes()
    with pytest.raises(m.Error, match='Invalid IP operation journal'):
        recover()
    assert m.journal_path('web01').read_bytes() == before


def test_legacy_restore_rejects_pending_ip(lab):
    import restore_recovery_point as restore
    journal = m.journal_path('web01')
    journal.parent.mkdir(mode=0o700)
    journal.write_text('{}')
    with pytest.raises(RuntimeError, match='Pending IP operation'):
        restore.require_legacy_only_destination(c.STATE_DIR, c.STATE_DIR / 'provisioning')


def test_pending_ip_drift_is_reported_even_for_corrupt_journal(tmp_path):
    from test_configuration_drift import DriftTest, lookup
    case = DriftTest()
    case.setUp()
    try:
        directory = case.directory / '.ip-operations'
        directory.mkdir()
        (directory / 'vm1.json').write_text('not json; secret marker')
        rc, rows = case.rows()
        assert rc == 1
        assert lookup(rows, 'ip.operation_pending', 'management')['status'] == 'MISMATCH'
        assert lookup(rows, 'network.ipv4', 'guest-runtime')['status'] == 'MATCH'
        # State has become unreadable; the pending finding remains visible.
        (case.directory / 'vm1.json').write_text('bad state')
        rc, rows = case.rows()
        assert rc == 2
        assert lookup(rows, 'ip.operation_pending', 'management')['status'] == 'MISMATCH'
    finally:
        case.doCleanups()


def test_preparation_failure_is_recoverable(lab, monkeypatch):
    generator = c.create_cloud_seed
    monkeypatch.setattr(c, 'create_cloud_seed', lambda *a: (_ for _ in ()).throw(OSError('generator failed')))
    with pytest.raises(OSError):
        set_ip()
    assert pending()['phase'] == 'PREPARED'
    assert not lab.events
    assert lab.seed.read_text() == 'original image'
    monkeypatch.setattr(c, 'create_cloud_seed', generator)
    assert recover('--resume', '--yes') == 0
    assert_converged(lab, '192.0.2.20/24')


def test_no_seed_update_recovery(lab):
    lab.fail = 'interrupt'
    with pytest.raises(KeyboardInterrupt):
        set_ip('--no-seed-update')
    lab.fail = None
    assert recover('--resume', '--yes') == 0
    assert lab.seed.read_text() == 'original image'
    assert_converged(lab, '192.0.2.20/24', seed=False)


def test_multiple_pending_records_are_not_blindly_recovered(lab):
    lab.fail = 'interrupt'
    with pytest.raises(KeyboardInterrupt):
        set_ip()
    (m.journal_path('web01').parent / 'other.json').write_text('{}')
    lab.fail = None
    with pytest.raises(m.Error, match='Multiple or invalid pending IP records'):
        recover('--resume', '--yes')
    assert pending()['phase'] == 'GUEST_APPLYING'


@pytest.mark.parametrize('image', ['rhel8.10', 'almalinux10', 'rocky9', 'centos-stream9', 'ol8.10'])
def test_rhel_family_stages_without_guest_exec(lab, monkeypatch, capsys, image):
    policy = m.yaml.safe_load(lab.path.read_text())
    policy['vm']['os_variant'] = image
    lab.path.write_text(m.yaml.safe_dump(policy))
    monkeypatch.setattr(m, 'agent', lambda *args, **kwargs: pytest.fail('unexpected guest RPC'))
    with pytest.raises(m.Error, match='seed update'):
        set_ip('--no-seed-update')
    assert set_ip('--dry-run') == 0
    assert not m.journal_path('web01').exists()
    assert set_ip() == 0
    assert 'require a reboot' in capsys.readouterr().out
    assert_converged(lab, '192.0.2.20/24', guest=False)
    assert lab.guest['ipv4']['address'] == '192.0.2.10/24'


def test_custom_rhel_identified_before_live_preview(lab, monkeypatch):
    policy = m.yaml.safe_load(lab.path.read_text())
    policy['storage'] = {'image': {'path': '/images/custom.qcow2'}}
    lab.path.write_text(m.yaml.safe_dump(policy))

    def osinfo(selector, request, deadline):
        assert request == {'execute': 'guest-get-osinfo'}
        return {'id': 'custom', 'id-like': 'rhel fedora'}

    monkeypatch.setattr(c, 'maintenance_agent_call', osinfo)
    monkeypatch.setattr(m, 'agent', lambda *args, **kwargs: pytest.fail('unexpected guest-exec'))
    assert set_ip() == 0
    assert_converged(lab, '192.0.2.20/24', guest=False)


def test_rhel_check_reads_addresses_for_bound_mac(lab, monkeypatch):
    policy = m.yaml.safe_load(lab.path.read_text())
    policy['vm']['os_variant'] = 'rhel9'
    mac = policy['network']['mac']
    def query(cmd, **kw):
        assert cmd[3:] == ['domifaddr', 'web01', '--source', 'agent', '--full']
        return SimpleNamespace(stdout=f'eth1 52:54:00:00:00:02 ipv4 192.0.2.99/24\n'
                                      f'eth0 {mac} ipv4 192.0.2.10/24\neth0 {mac} ipv6 fe80::1/64\n')
    monkeypatch.setattr(c, 'run', query)
    status = m.observe('web01', policy)
    assert status['ipv4']['status'] == 'MATCH'
    assert status['ipv4']['observed'] == ['192.0.2.10/24']
    assert status['ipv6']['observed'] == []


@pytest.mark.parametrize('config_only', [False, True])
def test_backup_start_after_preflight(lab, monkeypatch, config_only):
    prepare = m.prepare_operation_stage

    def backup_starts(*args, **kwargs):
        stage = prepare(*args, **kwargs)

        def active_backup(name):
            raise m.Error('Conflicting recovery operation')

        monkeypatch.setattr(c, 'check_recovery_metadata', active_backup)
        return stage

    monkeypatch.setattr(m, 'prepare_operation_stage', backup_starts)
    with pytest.raises(m.Error, match='Conflicting recovery operation'):
        set_ip(*(['--config-only'] if config_only else []))
    assert not lab.events
    assert lab.seed.read_text() == 'original image'
    assert m.yaml.safe_load(lab.path.read_text())['network']['ipv4']['address'] == '192.0.2.10/24'
    assert pending()['phase'] == 'PREPARED'


def test_verify_waits_for_preserved_static_family(monkeypatch):
    ns = guest(monkeypatch, {'ipv4': {'method': 'static', 'address': '192.0.2.10/24'}})
    v4, v6 = '192.0.2.10/24', '2001:db8::10/64'
    samples = iter([[v4], [v4, v6]])
    ns['addresses'] = lambda: next(samples)
    delays = []
    ns['time'] = SimpleNamespace(monotonic=lambda: 0, sleep=delays.append)
    assert ns['verify']({v6}) == [v4, v6]
    assert delays == [0.5]
