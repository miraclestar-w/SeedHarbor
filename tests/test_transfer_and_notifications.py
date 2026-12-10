import importlib
import time

from fastapi.testclient import TestClient

from qbclean import credentials, notifier, transfer
from qbclean.models import Connection, NotificationSettings, TransferPathRule
from qbclean.transmission import TransmissionClient


def _make_bencode_torrent(name: str, announce: str = '') -> bytes:
    parts = [b'd']
    if announce:
        enc = announce.encode('utf-8')
        parts.append(b'8:announce' + f'{len(enc)}:'.encode() + enc)
    name_b = name.encode('utf-8')
    parts.append(b'4:infod4:name' + f'{len(name_b)}:'.encode() + name_b + b'e')
    parts.append(b'e')
    return b''.join(parts)


class _FakeHttpResponse:
    def __init__(self, status_code=200, data=None):
        self.status_code = status_code
        self._data = data if data is not None else {'code': 200, 'message': 'success'}

    def json(self):
        return self._data


class _FakeHttpClient:
    sent = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url, json=None):
        _FakeHttpClient.sent.append((url, json))
        return _FakeHttpResponse(200, {'code': 200, 'message': 'success'})


class _FakeQB:
    def __init__(self, conn, tasks, *, version='v4.6.5', trackers=None, raw_torrents=None):
        self.conn = conn
        self._tasks = tasks
        self._version = version
        self._trackers = trackers or {}
        self._raw = raw_torrents or {}
        self.paused = []
        self.deleted = []

    def login(self):
        return self._version

    def infos(self):
        return list(self._tasks)

    def export_torrent(self, h):
        return self._raw.get(h, _make_bencode_torrent(f'Release.{h[:6]}', 'https://tracker.example/announce'))

    def raw_trackers(self, h):
        return list(self._trackers.get(h, ['https://tracker.example/announce']))

    def pause_tasks(self, hashes):
        self.paused.extend(hashes)

    def delete_tasks(self, hashes):
        self.deleted.extend(hashes)

    def close(self):
        pass


class _FakeTR:
    def __init__(self, conn, existing_hashes=(), verify_outcomes=None):
        self.conn = conn
        self.existing = set(h.lower() for h in existing_hashes)
        self.outcomes = verify_outcomes or {}
        self.added = []
        self.added_trackers = []
        self.verified = []
        self.started = []
        self.deleted = []
        self._polls = {}

    def login(self):
        return '4.0.5'

    def torrent_rows(self, fields, hashes=None):
        return [{'hash_string': h, 'name': h, 'download_dir': '/data'} for h in self.existing]

    def add_torrents(self, *, urls=(), files=(), save_path='', tags=(), paused=False):
        self.added.append({'files': files, 'save_path': save_path, 'tags': list(tags), 'paused': paused})
        return {'added': len(files)}

    def add_trackers(self, hashes, urls):
        raw = [TransmissionClient.raw_hash(h) for h in hashes]
        self.added_trackers.append((raw, list(urls)))

    def verify_torrents(self, hashes):
        self.verified.extend(TransmissionClient.raw_hash(h) for h in hashes)

    def torrent_verify_states(self, hashes):
        out = {}
        for ident in hashes:
            h = TransmissionClient.raw_hash(ident)
            self._polls[h] = self._polls.get(h, 0) + 1
            if self._polls[h] == 1:
                out[h] = {'hash_string': h, 'status': transfer.TR_STATUS_CHECK, 'percent_done': 0.5, 'recheck_progress': 0.5, 'error': 0, 'error_string': ''}
            else:
                outcome = self.outcomes.get(h, {'percent_done': 1.0, 'error': 0, 'error_string': ''})
                out[h] = {'hash_string': h, 'status': transfer.TR_STATUS_STOPPED, 'recheck_progress': 1.0, **outcome}
        return out

    def start_torrents(self, hashes):
        self.started.extend(TransmissionClient.raw_hash(h) for h in hashes)

    def delete_tasks(self, hashes):
        self.deleted.extend(TransmissionClient.raw_hash(h) for h in hashes)

    def close(self):
        pass


def test_bark_secret_coexists_with_passwords_and_masks(tmp_path):
    conn = Connection(qb_enabled=True, qb_url='http://127.0.0.1:8080', qb_password='secret-qb-pass')
    credentials.save_passwords(tmp_path, conn)
    credentials.save_notification_secret(tmp_path, 'https://api.day.app/MySuperSecretKey123')
    # Saving connection passwords again must preserve bark_url
    credentials.save_passwords(tmp_path, conn)
    loaded = credentials.load_passwords(tmp_path)
    assert loaded['qb_password'] == 'secret-qb-pass'
    assert loaded['bark_url'] == 'https://api.day.app/MySuperSecretKey123'

    s = NotificationSettings(bark_enabled=True, bark_url='https://api.day.app/MySuperSecretKey123')
    pub = s.public()
    assert pub['has_bark_url'] is True
    assert 'MySuperSecretKey123' not in pub['bark_url_masked']
    assert pub['bark_url_masked'] == 'https://api.day.app/••••••'
    assert 'bark_url' not in pub


def test_bark_notifier_dispatch_and_urgent_error():
    _FakeHttpClient.sent.clear()
    n = notifier.Notifier(client_factory=_FakeHttpClient)
    s = NotificationSettings(
        bark_enabled=True,
        bark_url='https://api.day.app/TestDeviceKey99',
        bark_group='SeedHarbor',
        bark_sound='bell',
        bark_urgent_on_error=True,
        notify_cleanup_done=True,
        notify_scan_done=False,
        notify_on_error=True,
    )
    assert n.dispatch(s, 'scan', title='Scan', body='done', sync=True) is False
    assert n.dispatch(s, 'cleanup', title='Cleanup Done', body='Freed 10 GiB', sync=True) is True
    assert n.dispatch(s, 'error', title='Job Failed', body='Timeout', is_error=True, sync=True) is True
    assert len(_FakeHttpClient.sent) == 2
    assert _FakeHttpClient.sent[0][1]['group'] == 'SeedHarbor'
    assert _FakeHttpClient.sent[0][1]['sound'] == 'bell'
    assert 'level' not in _FakeHttpClient.sent[0][1]
    assert _FakeHttpClient.sent[1][1]['level'] == 'timeSensitive'


def test_transfer_path_conversion_modes():
    rules = [
        TransferPathRule(mode='replace', source_prefix='/downloads/PT', target_prefix='/data/PT'),
        TransferPathRule(mode='sub', source_prefix='/mnt/media', target_prefix=''),
        TransferPathRule(mode='add', source_prefix='/movies', target_prefix='/vol1'),
    ]
    assert transfer.convert_path('/downloads/PT/4K', rules) == '/data/PT/4K'
    assert transfer.convert_path('/mnt/media/TV/Show1', rules) == '/TV/Show1'
    assert transfer.convert_path('/movies/2026', rules) == '/vol1/movies/2026'
    assert transfer.convert_path('/other/path', rules) == '/other/path'


def test_transfer_preview_and_execute_verify_gate():
    h_ok = 'a' * 40
    h_fail = 'b' * 40
    h_exists = 'c' * 40
    h_incomp = 'd' * 40

    qb_tasks = [
        {'hash': h_ok, 'name': 'Movie.OK', 'size': 10_000, 'progress': 1.0, 'state': 'uploading', 'save_path': '/downloads/PT', 'content_path': '/downloads/PT/Movie.OK', 'tags': 'hdhome, 4k', 'category': 'movies'},
        {'hash': h_fail, 'name': 'Movie.BadPath', 'size': 20_000, 'progress': 1.0, 'state': 'stalledUP', 'save_path': '/downloads/PT', 'content_path': '/downloads/PT/Movie.BadPath', 'tags': '', 'category': ''},
        {'hash': h_exists, 'name': 'Movie.AlreadyInTR', 'size': 30_000, 'progress': 1.0, 'state': 'uploading', 'save_path': '/downloads/PT', 'tags': '', 'category': ''},
        {'hash': h_incomp, 'name': 'Movie.Downloading', 'size': 40_000, 'progress': 0.45, 'state': 'downloading', 'save_path': '/downloads/PT', 'tags': '', 'category': ''},
    ]
    conn = Connection(
        qb_enabled=True, qb_url='http://127.0.0.1:8080',
        transmission_enabled=True, transmission_url='http://127.0.0.1:9091/transmission/rpc',
    )
    rules = [TransferPathRule(mode='replace', source_prefix='/downloads', target_prefix='/data')]

    fake_qb_holder = {}
    fake_tr_holder = {}

    def make_qb(c):
        inst = _FakeQB(
            c, qb_tasks,
            trackers={h_ok: ['https://extra.tracker/announce']},
            # Empty announce inside .torrent triggers missing-tracker fallback patch
            raw_torrents={h_ok: _make_bencode_torrent('Movie.OK', '')},
        )
        fake_qb_holder['qb'] = inst
        return inst

    def make_tr(c):
        inst = _FakeTR(
            c,
            existing_hashes=[h_exists],
            verify_outcomes={
                h_ok: {'percent_done': 1.0, 'error': 0, 'error_string': ''},
                h_fail: {'percent_done': 0.0, 'error': 0, 'error_string': ''},
            },
        )
        fake_tr_holder['tr'] = inst
        return inst

    prev = transfer.preview_transfer(
        connection=conn, source_id='qb', target_id='transmission',
        path_rules=rules, qb_factory=make_qb, tr_factory=make_tr,
    )
    assert prev['counts'] == {'total': 4, 'ready': 2, 'skip_exists': 1, 'skip_incomplete': 1, 'skip_transferred': 0, 'skip_dead': 0, 'in_tr_total': 1}
    ready_paths = {i['hash']: i['target_path'] for i in prev['items'] if i['status'] == 'ready'}
    assert ready_paths[h_ok] == '/data/PT'

    ledger = {}
    report = transfer.execute_transfer(
        connection=conn, source_id='qb', target_id='transmission',
        hashes=[h_ok, h_fail], path_rules=rules, switch_mode='pause_source',
        sync_tags=True, sync_category_as_label=True, extra_label='from-qb',
        verify_concurrency=2, skip_transferred=True,
        qb_factory=make_qb, tr_factory=make_tr,
        ledger=ledger, save_ledger=lambda d: None,
        progress=lambda d, t, m: None, poll_interval=0.0,
    )
    assert report['summary']['ok'] == 1
    assert report['summary']['verify_failed'] == 1
    assert report['failed_tr_hashes'] == [h_fail]

    qb_inst = fake_qb_holder['qb']
    tr_inst = fake_tr_holder['tr']
    # Both added paused=True with mapped save_path
    assert all(x['paused'] is True for x in tr_inst.added)
    assert all(x['save_path'] == '/data/PT' for x in tr_inst.added)
    assert tr_inst.added[0]['tags'] == ['hdhome', '4k', 'movies', 'from-qb']
    # Missing tracker patched
    assert tr_inst.added_trackers == [([h_ok], ['https://extra.tracker/announce'])]
    # 100% gate: only h_ok paused in qB and started in TR; h_fail untouched in qB and NOT started in TR!
    assert qb_inst.paused == [h_ok]
    assert qb_inst.deleted == []
    assert tr_inst.started == [h_ok]
    assert transfer.ledger_key('qb', 'transmission', h_ok) in ledger

    # Cleanup failed TR task (never deletes local data)
    cleaned = transfer.cleanup_failed_tr(connection=conn, target_id='transmission', hashes=[h_fail], tr_factory=make_tr)
    assert cleaned['removed'] == 1
    assert fake_tr_holder['tr'].deleted == [h_fail]


def test_server_notifications_and_transfer_routes(tmp_path, monkeypatch):
    monkeypatch.setenv('QBCLEAN_DATA', str(tmp_path))
    import qbclean.server as server
    server = importlib.reload(server)
    _FakeHttpClient.sent.clear()
    server.state.notifier = notifier.Notifier(client_factory=_FakeHttpClient)

    with TestClient(server.app) as client:
        headers = {'X-Local-Token': server.state.token}

        # 1. Save Bark settings and test delivery
        r = client.post('/api/notifications', headers=headers, json={
            'bark_enabled': True,
            'bark_url': 'https://api.day.app/SecretTestKey888',
            'bark_group': 'SeedHarbor',
            'notify_transfer_done': True,
        })
        assert r.status_code == 200
        body = r.json()
        assert body['settings']['has_bark_url'] is True
        assert 'SecretTestKey888' not in body['settings']['bark_url_masked']

        r_test = client.post('/api/notifications/test', headers=headers, json={})
        assert r_test.status_code == 200
        assert len(_FakeHttpClient.sent) == 1

        # 2. Configure qB + TR and run preview + execute via HTTP API
        server.state.connection = Connection(
            qb_enabled=True, qb_url='http://127.0.0.1:8080',
            transmission_enabled=True, transmission_url='http://127.0.0.1:9091/transmission/rpc',
        )
        h_one = 'e' * 40
        monkeypatch.setattr(server, 'QBClient', lambda c: _FakeQB(c, [
            {'hash': h_one, 'name': 'Demo.Movie', 'size': 5000, 'progress': 1.0, 'state': 'uploading', 'save_path': '/dl', 'tags': 'pt', 'category': ''}
        ]))
        monkeypatch.setattr(server, 'TransmissionClient', lambda c: _FakeTR(c))
        monkeypatch.setattr(transfer, 'STOP_GRACE_SEC', 0.0)

        ep = client.get('/api/transfer/endpoints', headers=headers)
        assert ep.status_code == 200
        assert len(ep.json()['sources']) == 1
        assert len(ep.json()['targets']) == 1

        prev = client.post('/api/transfer/preview', headers=headers, json={
            'source_id': 'qb', 'target_id': 'transmission',
            'path_rules': [{'mode': 'replace', 'source_prefix': '/dl', 'target_prefix': '/tr'}],
        })
        assert prev.status_code == 200
        assert prev.json()['counts']['ready'] == 1

        ex = client.post('/api/transfer/execute', headers=headers, json={
            'source_id': 'qb', 'target_id': 'transmission', 'hashes': [h_one],
            'path_rules': [{'mode': 'replace', 'source_prefix': '/dl', 'target_prefix': '/tr'}],
            'switch_mode': 'pause_source',
        })
        assert ex.status_code == 200

        # Wait briefly for background job to finish
        for _ in range(40):
            j = client.get('/api/job', headers=headers).json()
            if j and j.get('status') != 'running':
                break
            time.sleep(0.05)
        assert j['status'] == 'done'
        assert server.state.transfer_report['summary']['ok'] == 1
        # Wait briefly for async Bark dispatch
        for _ in range(20):
            if len(_FakeHttpClient.sent) >= 2:
                break
            time.sleep(0.05)
        assert len(_FakeHttpClient.sent) >= 2
        assert '转种' in _FakeHttpClient.sent[-1][1]['title']

        # 3. Unified job cancellation works on any running background job
        started_flag = []
        def long_work(progress):
            started_flag.append(True)
            for i in range(1, 50):
                progress(i, 50, f'步骤 {i}')
                time.sleep(0.02)

        server.start_job('模拟长任务', long_work, kind='disk')
        for _ in range(30):
            if started_flag:
                break
            time.sleep(0.01)
        rc = client.post('/api/job/cancel', headers=headers)
        assert rc.status_code == 200
        for _ in range(40):
            j2 = client.get('/api/job', headers=headers).json()
            if j2 and j2.get('status') != 'running':
                break
            time.sleep(0.02)
        assert j2['status'] == 'cancelled'


def test_transfer_strict_per_item_stop_grace(monkeypatch):
    """Fix 1: force_wait=True sleeps until min(ready_at) and NEVER bypasses ready_at for later items."""
    h1 = '1' * 40
    h2 = '2' * 40
    clock = {'t': 100.0}
    events = []

    def fake_time():
        return clock['t']

    def fake_sleep(sec):
        clock['t'] += float(sec)

    monkeypatch.setattr(transfer.time, 'time', fake_time)
    monkeypatch.setattr(transfer.time, 'sleep', fake_sleep)

    qb_tasks = [
        {'hash': h1, 'name': 'Movie.1', 'size': 1000, 'progress': 1.0, 'state': 'uploading', 'save_path': '/dl'},
        {'hash': h2, 'name': 'Movie.2', 'size': 2000, 'progress': 1.0, 'state': 'uploading', 'save_path': '/dl'},
    ]
    conn = Connection(
        qb_enabled=True, qb_url='http://127.0.0.1:8080',
        transmission_enabled=True, transmission_url='http://127.0.0.1:9091/transmission/rpc',
    )

    class _ClockQB(_FakeQB):
        def pause_tasks(self, hashes):
            events.append(('pause', list(hashes), round(clock['t'], 2)))
            super().pause_tasks(hashes)

        def delete_tasks(self, hashes):
            events.append(('delete', list(hashes), round(clock['t'], 2)))
            super().delete_tasks(hashes)

    class _StaggeredTR(_FakeTR):
        def torrent_verify_states(self, hashes):
            out = {}
            for ident in hashes:
                h = TransmissionClient.raw_hash(ident)
                self._polls[h] = self._polls.get(h, 0) + 1
                # h1 finishes on poll 1 (t=101.0), h2 finishes on poll 3 (t=103.0)
                done_poll = 1 if h == h1 else 3
                if self._polls[h] < done_poll:
                    out[h] = {'hash_string': h, 'status': transfer.TR_STATUS_CHECK, 'percent_done': 0.5, 'recheck_progress': 0.5, 'error': 0, 'error_string': ''}
                else:
                    out[h] = {'hash_string': h, 'status': transfer.TR_STATUS_STOPPED, 'recheck_progress': 1.0, 'percent_done': 1.0, 'error': 0, 'error_string': ''}
            return out

        def start_torrents(self, hashes):
            raw = [TransmissionClient.raw_hash(h) for h in hashes]
            events.append(('start', raw, round(clock['t'], 2)))
            super().start_torrents(hashes)

    report = transfer.execute_transfer(
        connection=conn, source_id='qb', target_id='transmission',
        hashes=[h1, h2], path_rules=[], switch_mode='delete_source',
        sync_tags=False, sync_category_as_label=False, extra_label='',
        verify_concurrency=2, skip_transferred=False,
        qb_factory=lambda c: _ClockQB(c, qb_tasks),
        tr_factory=lambda c: _StaggeredTR(c),
        ledger={}, save_ledger=lambda d: None,
        progress=lambda d, t, m: None,
        poll_interval=1.0, stop_grace_sec=5.0,
    )
    assert report['summary']['ok'] == 2
    # h1 paused at 101.0 -> ready at 106.0; h2 paused at 103.0 -> ready at 108.0.
    # Neither may be deleted/started before its own ready_at!
    pause_times = {h: t for kind, hs, t in events if kind == 'pause' for h in hs}
    delete_times = {h: t for kind, hs, t in events if kind == 'delete' for h in hs}
    start_times = {h: t for kind, hs, t in events if kind == 'start' for h in hs}
    assert delete_times[h1] - pause_times[h1] >= 5.0
    assert delete_times[h2] - pause_times[h2] >= 5.0
    assert start_times[h1] == 106.0
    assert start_times[h2] == 108.0


def test_transfer_batched_delete_and_start_with_fallback():
    """Fix 2: Batched qb.delete_tasks + tr.start_torrents in both modes, plus per-item fallback on error."""
    h1 = '3' * 40
    h2 = '4' * 40
    qb_tasks = [
        {'hash': h1, 'name': 'Batch.1', 'size': 1000, 'progress': 1.0, 'state': 'uploading', 'save_path': '/dl'},
        {'hash': h2, 'name': 'Batch.2', 'size': 2000, 'progress': 1.0, 'state': 'uploading', 'save_path': '/dl'},
    ]
    conn = Connection(
        qb_enabled=True, qb_url='http://127.0.0.1:8080',
        transmission_enabled=True, transmission_url='http://127.0.0.1:9091/transmission/rpc',
    )

    # 2a. delete_source happy path: 1 batched delete_tasks call + 1 batched start_torrents call
    delete_calls = []
    start_calls = []

    class _BatchQB(_FakeQB):
        def delete_tasks(self, hashes):
            delete_calls.append(list(hashes))
            super().delete_tasks(hashes)

    class _BatchTR(_FakeTR):
        def start_torrents(self, hashes):
            start_calls.append(list(hashes))
            super().start_torrents(hashes)

    rep1 = transfer.execute_transfer(
        connection=conn, source_id='qb', target_id='transmission',
        hashes=[h1, h2], path_rules=[], switch_mode='delete_source',
        sync_tags=False, sync_category_as_label=False, extra_label='',
        verify_concurrency=2, skip_transferred=False,
        qb_factory=lambda c: _BatchQB(c, qb_tasks),
        tr_factory=lambda c: _BatchTR(c),
        ledger={}, save_ledger=lambda d: None,
        progress=lambda d, t, m: None, poll_interval=0.0,
    )
    assert rep1['summary']['ok'] == 2
    assert delete_calls == [[h1, h2]]
    assert start_calls == [['tr:' + h1, 'tr:' + h2]]

    # 2b. pause_source happy path: 0 delete_tasks calls + 1 batched start_torrents call
    delete_calls.clear()
    start_calls.clear()
    rep2 = transfer.execute_transfer(
        connection=conn, source_id='qb', target_id='transmission',
        hashes=[h1, h2], path_rules=[], switch_mode='pause_source',
        sync_tags=False, sync_category_as_label=False, extra_label='',
        verify_concurrency=2, skip_transferred=False,
        qb_factory=lambda c: _BatchQB(c, qb_tasks),
        tr_factory=lambda c: _BatchTR(c),
        ledger={}, save_ledger=lambda d: None,
        progress=lambda d, t, m: None, poll_interval=0.0,
    )
    assert rep2['summary']['ok'] == 2
    assert delete_calls == []
    assert start_calls == [['tr:' + h1, 'tr:' + h2]]
    assert rep2['paused_source_hashes'] == [h1, h2]

    # 2c. delete_source partial failure: batch qb.delete_tasks fails -> per-item fallback isolates h2
    delete_calls.clear()
    start_calls.clear()

    class _PartialFailQB(_FakeQB):
        def delete_tasks(self, hashes):
            delete_calls.append(list(hashes))
            if h2 in hashes:
                raise RuntimeError('qb delete boom on h2')
            super().delete_tasks(hashes)

    rep3 = transfer.execute_transfer(
        connection=conn, source_id='qb', target_id='transmission',
        hashes=[h1, h2], path_rules=[], switch_mode='delete_source',
        sync_tags=False, sync_category_as_label=False, extra_label='',
        verify_concurrency=2, skip_transferred=False,
        qb_factory=lambda c: _PartialFailQB(c, qb_tasks),
        tr_factory=lambda c: _BatchTR(c),
        ledger={}, save_ledger=lambda d: None,
        progress=lambda d, t, m: None, poll_interval=0.0,
    )
    assert rep3['summary']['ok'] == 1
    assert rep3['summary']['error'] == 1
    assert delete_calls == [[h1, h2], [h1], [h2]]
    assert start_calls == [['tr:' + h1]]


def test_transfer_partial_history_persisted_on_crash(tmp_path, monkeypatch):
    """Fix 3: Mid-run crash after >=1 ok item still persists transfer-last-report.json and transfer-history.json."""
    monkeypatch.setenv('QBCLEAN_DATA', str(tmp_path))
    import qbclean.server as server
    server = importlib.reload(server)
    _FakeHttpClient.sent.clear()
    server.state.notifier = notifier.Notifier(client_factory=_FakeHttpClient)

    h1 = '5' * 40
    h2 = '6' * 40

    class _CrashingTR(_FakeTR):
        def __init__(self, conn):
            super().__init__(conn)
            self._verify_calls = 0

        def torrent_verify_states(self, hashes):
            self._verify_calls += 1
            if self._verify_calls >= 3:
                raise RuntimeError('simulated TR RPC disconnect mid-run')
            return super().torrent_verify_states(hashes)

    with TestClient(server.app) as client:
        headers = {'X-Local-Token': server.state.token}
        server.state.connection = Connection(
            qb_enabled=True, qb_url='http://127.0.0.1:8080',
            transmission_enabled=True, transmission_url='http://127.0.0.1:9091/transmission/rpc',
        )
        monkeypatch.setattr(server, 'QBClient', lambda c: _FakeQB(c, [
            {'hash': h1, 'name': 'OK.First', 'size': 1000, 'progress': 1.0, 'state': 'uploading', 'save_path': '/dl', 'tags': '', 'category': ''},
            {'hash': h2, 'name': 'Crash.Second', 'size': 2000, 'progress': 1.0, 'state': 'uploading', 'save_path': '/dl', 'tags': '', 'category': ''},
        ]))
        monkeypatch.setattr(server, 'TransmissionClient', lambda c: _CrashingTR(c))
        monkeypatch.setattr(transfer, 'STOP_GRACE_SEC', 0.0)

        ex = client.post('/api/transfer/execute', headers=headers, json={
            'source_id': 'qb', 'target_id': 'transmission', 'hashes': [h1, h2],
            'switch_mode': 'pause_source', 'verify_concurrency': 1,
        })
        assert ex.status_code == 200

        for _ in range(60):
            j = client.get('/api/job', headers=headers).json()
            if j and j.get('status') != 'running':
                break
            time.sleep(0.05)

        assert j['status'] == 'error'
        assert (tmp_path / 'transfer-last-report.json').exists()
        assert (tmp_path / 'transfer-history.json').exists()
        assert server.state.transfer_report['summary']['ok'] == 1
        assert len(server.state.transfer_history) == 1
        assert server.state.transfer_history[0]['summary']['ok'] == 1


def test_transfer_preview_last_activity_and_skip_dead():
    """Fix 4: Preview exposes last_activity: int and marks dead torrents as skip_dead when skip_dead=True."""
    h_ok = '7' * 40
    h_dead_task = '8' * 40
    h_dead_torrent = '9' * 40
    h_fallback_ts = 'a' * 39 + '1'

    qb_tasks = [
        {'hash': h_ok, 'name': 'Alive.Movie', 'size': 1000, 'progress': 1.0, 'state': 'uploading', 'save_path': '/dl', 'last_activity': 1700000100},
        {'hash': h_dead_task, 'name': 'Dead.Unregistered', 'size': 2000, 'progress': 1.0, 'state': 'stalledUP', 'save_path': '/dl', 'completion_on': 1700000200},
        {'hash': h_dead_torrent, 'name': 'Dead.Banned', 'size': 3000, 'progress': 1.0, 'state': 'stalledUP', 'save_path': '/dl', 'added_on': 1700000300},
        {'hash': h_fallback_ts, 'name': 'NoTs.Movie', 'size': 4000, 'progress': 1.0, 'state': 'uploading', 'save_path': '/dl'},
    ]
    data_view = {
        'tasks': [
            {'hash': h_dead_task, 'anomalies': [{'type': 'removed', 'message': 'Unregistered torrent', 'label': '站点返回种子不存在'}]},
        ],
        'torrents': [
            {'hash': h_dead_torrent, 'tracker_msg': 'Torrent has been banned from tracker'},
        ],
    }
    conn = Connection(
        qb_enabled=True, qb_url='http://127.0.0.1:8080',
        transmission_enabled=True, transmission_url='http://127.0.0.1:9091/transmission/rpc',
    )

    prev = transfer.preview_transfer(
        connection=conn, source_id='qb', target_id='transmission',
        path_rules=[], qb_factory=lambda c: _FakeQB(c, qb_tasks), tr_factory=lambda c: _FakeTR(c),
        data_view=data_view, skip_dead=True,
    )
    assert prev['counts']['ready'] == 2
    assert prev['counts']['skip_dead'] == 2
    by_h = {item['hash']: item for item in prev['items']}
    assert by_h[h_ok]['last_activity'] == 1700000100 and isinstance(by_h[h_ok]['last_activity'], int)
    assert by_h[h_dead_task]['last_activity'] == 1700000200
    assert by_h[h_dead_torrent]['last_activity'] == 1700000300
    assert by_h[h_fallback_ts]['last_activity'] == 0
    assert by_h[h_dead_task]['status'] == 'skip_dead'
    assert 'Unregistered torrent' in by_h[h_dead_task]['reason']
    assert by_h[h_dead_torrent]['status'] == 'skip_dead'
    assert 'banned' in by_h[h_dead_torrent]['reason'].lower()

    # With skip_dead=False, dead torrents stay ready
    prev_no_skip = transfer.preview_transfer(
        connection=conn, source_id='qb', target_id='transmission',
        path_rules=[], qb_factory=lambda c: _FakeQB(c, qb_tasks), tr_factory=lambda c: _FakeTR(c),
        data_view=data_view, skip_dead=False,
    )
    assert prev_no_skip['counts']['ready'] == 4
    assert prev_no_skip['counts']['skip_dead'] == 0
