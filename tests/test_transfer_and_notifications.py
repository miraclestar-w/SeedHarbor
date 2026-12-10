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
    assert prev['counts'] == {'total': 4, 'ready': 2, 'skip_exists': 1, 'skip_incomplete': 1, 'skip_transferred': 0, 'in_tr_total': 1}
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
