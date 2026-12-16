"""Unit and integration tests for v0.3.0 client workbench, log buffer, and poster cache."""
import importlib
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from qbclean import log_buffer, poster_cache
from qbclean.client_hub import ClientSyncHub, _normalize_qb_row


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class _FakeQB:
    calls = []

    def __init__(self, config):
        self.config = config

    def login(self):
        return None

    def close(self):
        return None

    def get(self, path, params=None):
        if path == 'sync/maindata':
            return _FakeResponse({
                'rid': 1,
                'full_update': True,
                'server_state': {'use_alt_speed_limits': False, 'dl_rate_limit': 0, 'up_rate_limit': 1024 * 500},
                'torrents': {
                    'aaa111': {
                        'name': 'Movie.2025.2160p.WEB-DL-TEST',
                        'size': 2_000_000_000,
                        'progress': 1.0,
                        'state': 'uploading',
                        'upspeed': 102400,
                        'dlspeed': 0,
                        'uploaded': 4_000_000_000,
                        'ratio': 2.0,
                        'added_on': 1700000000,
                        'save_path': '/vol1/PT',
                        'category': 'movies',
                        'tags': 'mteam,keep',
                        'tracker': 'https://kp.m-team.cc/announce?pass' + 'key=' + 'secret1234567890' + '1234567890',
                    },
                },
            })
        raise AssertionError(f'unexpected path: {path}')

    def files(self, h):
        return [{'name': 'movie.mkv', 'size': 2_000_000_000, 'progress': 1.0}]

    def trackers(self, h):
        return [{'url': 'https://kp.m-team.cc/announce', 'status': 2, 'msg': 'Working'}]

    def peers(self, h):
        return [{'ip': '127.0.0.1', 'client': 'qBittorrent'}]

    def start_tasks(self, hashes):
        _FakeQB.calls.append(('start', list(hashes)))

    def pause_tasks(self, hashes):
        _FakeQB.calls.append(('pause', list(hashes)))

    def recheck_tasks(self, hashes):
        _FakeQB.calls.append(('recheck', list(hashes)))

    def reannounce_tasks(self, hashes):
        _FakeQB.calls.append(('reannounce', list(hashes)))

    def delete_tasks(self, hashes):
        _FakeQB.calls.append(('delete_task', list(hashes)))

    def set_speed_limits(self, **kwargs):
        _FakeQB.calls.append(('speed_limits', kwargs))
        return {'alt_enabled': bool(kwargs.get('alt_enabled')), 'dl_limit_kib': kwargs.get('dl_limit_kib') or 0, 'up_limit_kib': kwargs.get('up_limit_kib') or 0}

    def get_preferences(self):
        return {'save_path': '/vol1/PT', 'max_active_uploads': 20}

    def set_preferences(self, req):
        _FakeQB.calls.append(('set_preferences', req.model_dump()))
        return {'save_path': '/vol1/PT', 'max_active_uploads': 30}


@pytest.fixture
def v030_context(tmp_path, monkeypatch):
    monkeypatch.setenv('QBCLEAN_DATA', str(tmp_path))
    from qbclean import server
    importlib.reload(server)
    _FakeQB.calls = []
    monkeypatch.setattr(server, 'QBClient', _FakeQB)
    with TestClient(server.app) as client:
        token = client.get('/api/bootstrap').json()['token']
        headers = {'X-Local-Token': token}
        server.state.connection.qb_enabled = True
        server.state.connection.qb_url = 'http://127.0.0.1:8080'
        yield server, client, headers


def test_log_buffer_redaction_and_filtering():
    synthetic_secret = 'abcdef1234567890' * 2
    log_buffer.record_event('INFO', 'unit', 'sync https://kp.m-team.cc/announce?pass' + 'key=' + synthetic_secret + ' ok')
    log_buffer.record_event('WARNING', 'unit', 'slow response 401ms')
    log_buffer.record_event('ERROR', 'unit', 'boom timeout')

    all_logs = log_buffer.get_logs(limit=50, level='all', q='unit')
    assert all_logs['total'] >= 3
    joined = '\n'.join(x['message'] for x in all_logs['lines'])
    assert synthetic_secret not in joined

    err_only = log_buffer.get_logs(limit=50, level='error', q='boom')
    assert err_only['total'] >= 1
    assert all(x['level'] in ('ERROR', 'CRITICAL') for x in err_only['lines'])

    warn_up = log_buffer.get_logs(limit=50, level='warn', q='unit')
    assert all(x['level'] in ('WARNING', 'WARN', 'ERROR', 'CRITICAL') for x in warn_up['lines'])


def test_poster_cache_url_whitelist_and_concurrent_writes(tmp_path):
    assert poster_cache._is_allowed_image_url('https://img1.doubanio.com/view/photo/s_ratio_poster/public/p1.jpg')
    assert poster_cache._is_allowed_image_url('https://m.media-amazon.com/images/M/test._V1_UX420_.jpg')
    assert not poster_cache._is_allowed_image_url('http://img1.doubanio.com/p1.jpg')
    assert not poster_cache._is_allowed_image_url('https://doubanio.com.evil.example/p1.jpg')
    assert not poster_cache._is_allowed_image_url('https://127.0.0.1/internal.png')
    assert not poster_cache._is_allowed_image_url('file:///etc/passwd')
    assert 'image/svg+xml' not in poster_cache._ALLOWED_IMAGE_TYPES

    errors = []
    with patch.object(poster_cache, 'data_directory', return_value=tmp_path):
        key = ('dune', '2021')
        now = time.time()

        def worker(idx):
            try:
                poster_cache._write_disk(key, {'poster': f'data:image/jpeg;base64,AA{idx}', 'title': 'Dune', 'year': '2021', 'source': 'imdb'}, 60.0, now)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors
        hit = poster_cache._read_disk(key, now + 5.0)
        assert hit is not None and hit['title'] == 'Dune'
        assert not list((tmp_path / 'poster-cache').glob('*.tmp'))


def test_client_hub_close_is_idempotent_and_reentrant():
    hub = ClientSyncHub(qb_factory=lambda: _FakeQB, tr_factory=lambda: None)
    cfg = SimpleNamespace(
        qb_enabled=True, qb_url='http://127.0.0.1:8080', qb_fallback_urls=(), qb_username='', qb_password='',
        transmission_enabled=False, transmission_url='', transmission_fallback_urls=(),
        transmission_username='', transmission_password='',
    )
    res1 = hub.query(cfg, client_id='qb', force=True)
    assert res1['summary']['total'] == 1
    hub.close()
    hub.close()
    res2 = hub.query(cfg, client_id='qb', force=True)
    assert res2['summary']['total'] == 1
    hub.close()


def test_client_workbench_routes_and_guards(v030_context):
    server, client, headers = v030_context

    # Query torrents & widget summary
    r = client.get('/api/client/torrents?client_id=qb&force=true', headers=headers)
    assert r.status_code == 200
    data = r.json()
    assert data['summary']['total'] == 1
    assert data['torrents'][0]['hash'] == 'aaa111'

    w = client.get('/api/widget/summary', headers=headers)
    assert w.status_code == 200
    assert w.json()['total'] == 1

    # Detail endpoint
    det = client.get('/api/client/torrent-detail?client_id=qb&hash=aaa111', headers=headers)
    assert det.status_code == 200
    assert det.json()['file_total'] == 1
    assert len(det.json()['trackers']) == 1

    # Mutation requires token (403 without token)
    assert client.post('/api/client/action', json={'action': 'pause', 'hashes': ['aaa111']}).status_code == 403

    # Valid action, speed limits, preferences
    act = client.post('/api/client/action', headers=headers, json={'action': 'pause', 'hashes': ['aaa111']})
    assert act.status_code == 200 and act.json()['count'] == 1

    lim = client.post('/api/client/speed-limits', headers=headers, json={'client_id': 'qb', 'alt_enabled': True})
    assert lim.status_code == 200 and lim.json()['ok'] is True

    gp = client.get('/api/client/preferences?client_id=qb', headers=headers)
    assert gp.status_code == 200 and 'qb' in gp.json()['preferences']

    sp = client.post('/api/client/preferences', headers=headers, json={'client_id': 'qb', 'raw': {'max_active_uploads': 30}})
    assert sp.status_code == 200 and sp.json()['ok'] is True

    # Blocked while a background job is running
    server.state.job = {'status': 'running'}
    assert client.post('/api/client/action', headers=headers, json={'action': 'pause', 'hashes': ['aaa111']}).status_code == 409
    server.state.job = None

    # Logs & poster routes
    logs = client.get('/api/logs?limit=20&level=all', headers=headers)
    assert logs.status_code == 200 and 'lines' in logs.json()

    with patch('qbclean.api.torrents.lookup_poster', return_value={'poster': '', 'title': 'Dune', 'year': '2021', 'source': ''}):
        pr = client.get('/api/media/poster?q=Dune&year=2021', headers=headers)
        assert pr.status_code == 200 and pr.json()['title'] == 'Dune'
