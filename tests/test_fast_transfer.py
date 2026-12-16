from threading import Event

import pytest

from qbclean import fast_transfer, transfer
from qbclean.models import Connection, TransferPathRule


def _single_file_torrent(name: str, length: int) -> bytes:
    return fast_transfer.bencode({
        b'announce': b'https://tracker.example/announce',
        b'info': {b'name': name.encode('utf-8'), b'length': length},
    })


def _multi_file_torrent(name: str, files: list[tuple[list[str], int]]) -> bytes:
    return fast_transfer.bencode({
        b'announce': b'https://tracker.example/announce',
        b'info': {
            b'name': name.encode('utf-8'),
            b'files': [{b'length': sz, b'path': [p.encode('utf-8') for p in parts]} for parts, sz in files],
        },
    })


class _FakeQB:
    def __init__(self, conn, tasks, raw_map):
        self.tasks = tasks
        self.raw_map = raw_map
        self.paused = []
        self.deleted = []

    def login(self):
        return 'v4.6.5'

    def infos(self):
        return [t for t in self.tasks if t['hash'] not in self.deleted]

    def export_torrent(self, h):
        return self.raw_map[h]

    def pause_tasks(self, hashes):
        self.paused.extend(hashes)

    def delete_tasks(self, hashes):
        self.deleted.extend(hashes)

    def close(self):
        pass


class _FakeTRState:
    def __init__(self):
        self.online = True
        self.rows = []


class _FakeTR:
    def __init__(self, state: _FakeTRState):
        self.state = state

    def login(self):
        if not self.state.online:
            raise RuntimeError('connection refused')
        return '4.0.5'

    def torrent_rows(self, fields, hashes=None):
        if not self.state.online:
            raise RuntimeError('connection refused')
        return list(self.state.rows)

    def close(self):
        pass


class _FakeSSH:
    def __init__(self, tr_state: _FakeTRState, stat_results: dict, *, fail_inject: bool = False, keep_tr_online: bool = False):
        self.tr_state = tr_state
        self.stat_results = stat_results
        self.fail_inject = fail_inject
        self.keep_tr_online = keep_tr_online
        self.cmds = []
        self.injected = []

    def run_cmd(self, cmd, *, use_sudo=False, timeout=60):
        self.cmds.append(cmd)
        if 'stop' in cmd and not self.keep_tr_online:
            self.tr_state.online = False
        elif 'start' in cmd:
            self.tr_state.online = True
        return 0, 'ok', ''

    def batch_stat_torrents(self, specs, *, use_sudo=False):
        return dict(self.stat_results)

    def inject_resume_bundle(self, tr_config_dir, bundle, *, use_sudo=True, create_backup=True):
        if self.fail_inject:
            raise RuntimeError('disk full during backup')
        self.injected.extend(bundle)
        return {'backup': tr_config_dir + '/resume.bak.123', 'written': [x['hash'] for x in bundle], 'skipped': []}

    def close(self):
        pass


def test_bencode_and_resume_roundtrip():
    raw_multi = _multi_file_torrent('Show.S01', [(['E01.mkv'], 1000), (['E02.mkv'], 2000)])
    name, files = fast_transfer.extract_torrent_files(raw_multi)
    assert name == 'Show.S01'
    assert files == [('Show.S01/E01.mkv', 1000, False), ('Show.S01/E02.mkv', 2000, False)]

    resume = fast_transfer.build_tr_resume(
        torrent_name=name,
        target_dir='/vol2/1000/PT',
        rel_files=[f[0] for f in files],
        file_mtimes=[1700000001, 1700000002],
        labels=['PT', 'from-qb'],
        added_date=1700000000,
        done_date=1700000010,
        paused=False,
    )
    decoded, _ = transfer._bdecode_at(resume, 0)
    assert decoded[b'destination'] == b'/vol2/1000/PT'
    assert decoded[b'labels'] == [b'PT', b'from-qb']
    assert decoded[b'paused'] == 0
    assert decoded[b'progress'][b'blocks'] == b'all'
    assert decoded[b'progress'][b'have'] == b'all'
    assert decoded[b'progress'][b'pieces'] == b'all'
    assert decoded[b'progress'][b'mtimes'] == [1700000001, 1700000002]


def test_fast_transfer_enforces_stat_and_post_restart_rpc_gates():
    h_ok = '1' * 40
    h_bad_stat = '2' * 40
    h_bad_tr_load = '3' * 40

    tasks = [
        {'hash': h_ok, 'name': 'OK.mkv', 'size': 500, 'progress': 1.0, 'state': 'uploading', 'save_path': '/dl', 'tags': 'pt', 'category': 'movie'},
        {'hash': h_bad_stat, 'name': 'Missing.mkv', 'size': 600, 'progress': 1.0, 'state': 'uploading', 'save_path': '/dl', 'tags': '', 'category': ''},
        {'hash': h_bad_tr_load, 'name': 'PartialInTR.mkv', 'size': 700, 'progress': 1.0, 'state': 'uploading', 'save_path': '/dl', 'tags': '', 'category': ''},
    ]
    raw_map = {
        h_ok: _single_file_torrent('OK.mkv', 500),
        h_bad_stat: _single_file_torrent('Missing.mkv', 600),
        h_bad_tr_load: _single_file_torrent('PartialInTR.mkv', 700),
    }
    conn = Connection(
        qb_enabled=True, qb_url='http://127.0.0.1:8080',
        transmission_enabled=True, transmission_url='http://127.0.0.1:9091/transmission/rpc',
        ssh_enabled=True, ssh_host='127.0.0.1', ssh_username='user',
    )
    qb_holder = {}
    tr_state = _FakeTRState()
    ssh_inst = _FakeSSH(tr_state, {
        h_ok: {'ok': True, 'mtimes': [1700000000], 'error': ''},
        h_bad_stat: {'ok': False, 'mtimes': [], 'error': '文件不存在或无权读取：Missing.mkv'},
        h_bad_tr_load: {'ok': True, 'mtimes': [1700000000], 'error': ''},
    })

    # Simulate TR after restart: h_ok is 100%, h_bad_tr_load is only 0%
    orig_run_cmd = ssh_inst.run_cmd
    def run_cmd_with_load(cmd, *, use_sudo=False, timeout=60):
        res = orig_run_cmd(cmd, use_sudo=use_sudo, timeout=timeout)
        if 'start' in cmd:
            tr_state.rows = [
                {'hash_string': h_ok, 'percent_done': 1.0, 'error': 0, 'error_string': '', 'status': 6},
                {'hash_string': h_bad_tr_load, 'percent_done': 0.0, 'error': 0, 'error_string': '', 'status': 0},
            ]
        return res
    ssh_inst.run_cmd = run_cmd_with_load

    def make_qb(c):
        inst = _FakeQB(c, tasks, raw_map)
        qb_holder['qb'] = inst
        return inst

    ledger = {}
    report = fast_transfer.execute_fast_transfer(
        connection=conn,
        source_id='qb',
        target_id='transmission',
        hashes=[h_ok, h_bad_stat, h_bad_tr_load],
        path_rules=[TransferPathRule(mode='replace', source_prefix='/dl', target_prefix='/tr')],
        tr_config_dir='/vol1/@appdata/transmission',
        tr_stop_cmd='tr stop',
        tr_start_cmd='tr start',
        switch_mode='delete_source',
        sync_tags=True,
        sync_category_as_label=True,
        extra_label='from-qb',
        skip_transferred=True,
        qb_factory=make_qb,
        tr_factory=lambda c: _FakeTR(tr_state),
        ledger=ledger,
        save_ledger=lambda d: None,
        progress=lambda d, t, m: None,
        ssh_factory=lambda c: ssh_inst,
        stop_grace_sec=0.0,
    )

    assert report['fast_mode'] is True
    assert report['summary']['ok'] == 1
    assert report['summary']['verify_failed'] == 2
    assert report['backup_path'] == '/vol1/@appdata/transmission/resume.bak.123'
    # h_bad_stat never injected and never paused/deleted in qB
    assert {x['hash'] for x in ssh_inst.injected} == {h_ok, h_bad_tr_load}
    assert h_bad_stat not in qb_holder['qb'].paused
    # ONLY h_ok (confirmed 100% after TR restart) was deleted from qB!
    assert qb_holder['qb'].deleted == [h_ok]
    assert h_bad_tr_load not in qb_holder['qb'].deleted


def test_fast_transfer_auto_restarts_tr_if_inject_fails():
    h_ok = '4' * 40
    tasks = [{'hash': h_ok, 'name': 'OK.mkv', 'size': 500, 'progress': 1.0, 'state': 'uploading', 'save_path': '/dl', 'tags': '', 'category': ''}]
    raw_map = {h_ok: _single_file_torrent('OK.mkv', 500)}
    conn = Connection(
        qb_enabled=True, qb_url='http://127.0.0.1:8080',
        transmission_enabled=True, transmission_url='http://127.0.0.1:9091/transmission/rpc',
        ssh_enabled=True, ssh_host='127.0.0.1', ssh_username='user',
    )
    tr_state = _FakeTRState()
    ssh_inst = _FakeSSH(tr_state, {h_ok: {'ok': True, 'mtimes': [1700000000], 'error': ''}}, fail_inject=True)
    qb_inst = _FakeQB(conn, tasks, raw_map)

    with pytest.raises(RuntimeError, match='disk full'):
        fast_transfer.execute_fast_transfer(
            connection=conn, source_id='qb', target_id='transmission', hashes=[h_ok],
            path_rules=[], tr_config_dir='/vol1/@appdata/transmission',
            tr_stop_cmd='tr stop', tr_start_cmd='tr start', switch_mode='delete_source',
            sync_tags=True, sync_category_as_label=True, extra_label='', skip_transferred=True,
            qb_factory=lambda c: qb_inst, tr_factory=lambda c: _FakeTR(tr_state),
            ledger={}, save_ledger=lambda d: None, progress=lambda d, t, m: None,
            ssh_factory=lambda c: ssh_inst, stop_grace_sec=0.0,
        )
    # TR MUST be restarted in finally even though inject failed, and qB task MUST NOT be deleted!
    assert 'tr start' in ssh_inst.cmds
    assert tr_state.online is True
    assert qb_inst.deleted == []


@pytest.mark.parametrize('fault', [
    'cancel_stat', 'cancel_write', 'cancel_delete', 'cancel_offline', 'cancel_manual_restart',
    'partial', 'disk_full', 'success',
])
def test_fast_transfer_checkpoints_and_cancellation(fault):
    hashes = [f'{i:040x}' for i in range(301)]
    tasks = [dict(hash=h, name=h, progress=1, state='uploading', save_path='/dl') for h in hashes]
    tasks[-1]['state'] = 'pausedUP'
    conn = Connection(qb_enabled=True, qb_url='http://localhost:8080',
                      transmission_enabled=True, transmission_url='http://localhost:9091')
    tr = _FakeTRState()
    cancel = Event()
    reports, checkpoints, saved, sizes = [], [], [], []

    class Client(_FakeQB):
        def delete_tasks(self, batch):
            if self.deleted and fault == 'partial':
                raise RuntimeError('second batch failed')
            super().delete_tasks(batch)
            if fault == 'cancel_delete':
                cancel.set()

    class Remote(_FakeSSH):
        def batch_stat_torrents(self, specs, **kwargs):
            if fault == 'cancel_stat':
                cancel.set()
            return super().batch_stat_torrents(specs, **kwargs)

        def inject_resume_bundle(self, config, bundle, **kwargs):
            sizes.append(len(bundle))
            if fault == 'cancel_manual_restart':
                tr.online = True
            if fault in ('cancel_write', 'cancel_offline', 'cancel_manual_restart'):
                cancel.set()
            return super().inject_resume_bundle(config, bundle, **kwargs)

        def run_cmd(self, cmd, **kwargs):
            result = super().run_cmd(cmd, **kwargs)
            if 'start' in cmd:
                tr.rows = [dict(hash_string=item['hash'], percent_done=1, error=0) for item in self.injected]
            return result

    qb = Client(conn, tasks, {h: _single_file_torrent(h, 500) for h in hashes})
    ssh = Remote(tr, {h: {'ok': True, 'mtimes': [123]} for h in hashes}, fail_inject=fault == 'disk_full')

    def run():
        return fast_transfer.execute_fast_transfer(
            connection=conn, source_id='qb', target_id='transmission', hashes=hashes,
            path_rules=[], tr_config_dir='/stub', tr_stop_cmd='tr stop',
            tr_start_cmd='' if fault in ('cancel_offline', 'cancel_manual_restart') else 'tr start',
            switch_mode='delete_source', sync_tags=True, sync_category_as_label=True, extra_label='',
            skip_transferred=True, qb_factory=lambda c: qb, tr_factory=lambda c: _FakeTR(tr),
            ledger={}, save_ledger=lambda d: saved.append(len(d)), progress=lambda *args: None,
            ssh_factory=lambda c: ssh, stop_grace_sec=0, cancel_event=cancel,
            on_report=reports.append, checkpoint=checkpoints.append)

    if fault in ('partial', 'disk_full'):
        with pytest.raises(RuntimeError, match='second batch|disk full'):
            run()
    else:
        result = run()
        assert result['summary'] == reports[-1]['summary']
        assert result['cancelled'] == reports[-1]['cancelled']
    report = reports[-1]
    assert tr.online == (fault != 'cancel_offline')
    assert bool(report['recovery_errors']) == (fault == 'cancel_offline')
    assert report['cancelled'] == fault.startswith('cancel')
    assert report['summary']['ok'] == len(qb.deleted)
    assert set(report['pending_source_hashes']) == set(qb.paused) - set(qb.deleted)
    if fault == 'cancel_stat':
        assert not qb.paused and not qb.deleted
    elif fault in ('partial', 'cancel_delete'):
        assert saved == [200]
        assert len(qb.deleted) == 200
        assert report['originally_paused_hashes'] == [hashes[-1]]
        assert any(c['removing_hashes'] == hashes[:200] for c in checkpoints)
    elif fault == 'success':
        assert sizes == [300, 1]
        assert saved == [200, 301]
    else:
        assert sizes == [300] and not qb.deleted
