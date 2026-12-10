import importlib
import json
from contextlib import contextmanager

import httpx
import pytest
from fastapi.testclient import TestClient

from qbclean import catalog_sync, qb_labels, releases, site_profiles, sites
from qbclean.engine import storage_estimate
from qbclean.models import Connection
from qbclean.ssh import HostKeyUnconfirmed, PinnedPolicy


def test_storage_estimate_falls_back_to_path_when_inode_missing():
    files = [
        {'path': '/data/a.mkv', 'size': 1000, 'allocated': 1000, 'nlink': 1},
        {'path': '/data/b.mkv', 'size': 2000, 'allocated': 2000, 'nlink': 1},
    ]
    result = storage_estimate(files)
    assert result['estimated_reclaim'] == 3000
    assert result['retained_by_hardlinks'] == 0
    assert result['logical_deleted'] == 3000


def test_ssh_pinned_policy_tofu_records_once_and_blocks_changes():
    class FakeKey:
        def __init__(self, raw):
            self._raw = raw

        def asbytes(self):
            return self._raw

    recorded = []
    policy = PinnedPolicy('', on_trust=recorded.append)
    policy.missing_host_key(None, 'nas.local', FakeKey(b'key-v1'))
    assert len(recorded) == 1 and recorded[0].startswith('SHA256:')

    pinned = PinnedPolicy(recorded[0])
    pinned.missing_host_key(None, 'nas.local', FakeKey(b'key-v1'))
    with pytest.raises(HostKeyUnconfirmed):
        pinned.missing_host_key(None, 'nas.local', FakeKey(b'key-v2'))


def test_infer_host_aliases_matches_unambiguous_downloader_tags():
    snapshot = {
        'torrents': [
            {'hash': 'a' * 40, 'name': 'Movie A', 'tags': '馒头', 'category': ''},
            {'hash': 'b' * 40, 'name': 'Movie B', 'tags': '馒头,保种', 'category': ''},
            {'hash': 'c' * 40, 'name': 'Movie C', 'tags': '馒头', 'category': ''},
            {'hash': 'd' * 40, 'name': 'Movie D', 'tags': 'HDHome', 'category': ''},
        ],
        'trackers': [
            {'id': 't1', 'host': 'unknown-mteam.example', 'hashes': ['a' * 40, 'b' * 40]},
            {'id': 't2', 'host': 'mixed.example', 'hashes': ['c' * 40, 'd' * 40]},
        ],
    }
    inferred = qb_labels.infer_host_aliases(snapshot, {}, sites.resolve_site)
    assert inferred.get('unknown-mteam.example') == 'ptd:mteam'
    assert 'mixed.example' not in inferred


def test_catalog_sync_reloads_mappings_profiles_releases_and_icons(tmp_path):
    orig_catalog = dict(sites.CATALOG)
    orig_mappings = dict(sites.SITE_MAPPINGS)
    orig_profiles = dict(site_profiles.CATALOG)
    orig_releases = dict(releases.CATALOG)

    remote_files = {
        'qbclean/data/site-mappings.json': json.dumps({
            'version': 1,
            'updated_at': '2026-12-07',
            'hosts': {'custom-tracker.example': 'custom:demo'},
            'sites': [{
                'id': 'custom:demo',
                'name': 'DemoStation',
                'aka': ['演示站'],
                'trackerUrls': ['https://custom-tracker.example/announce'],
                'icon': '/static/site-icons/demo-sync-icon.png',
            }],
        }).encode('utf-8'),
        'qbclean/data/site-profiles.json': json.dumps({
            **orig_profiles,
            'sites': {**orig_profiles['sites'], 'custom:demo': {'group': 'head', 'note': '在线同步分级', 'sources': []}},
        }).encode('utf-8'),
        'qbclean/data/release-groups.json': json.dumps({
            **orig_releases,
            'sites': [*orig_releases['sites'], {'id': 'mteam', 'label': 'M-Team', 'groups': ['DemoSyncGrp'], 'source': 'ptd'}],
        }).encode('utf-8'),
        'qbclean/static/site-icons/demo-sync-icon.png': b'\x89PNG\r\n\x1a\nfake',
    }

    class FakeResponse:
        def __init__(self, status_code, payload=b''):
            self.status_code = status_code
            self._payload = payload

        def raise_for_status(self):
            if self.status_code >= 400:
                raise httpx.HTTPStatusError('err', request=None, response=None)

        def iter_bytes(self):
            yield self._payload

    class FakeHTTP:
        @contextmanager
        def stream(self, method, url, headers=None):
            rel = url.removeprefix(catalog_sync.RAW_BASE)
            if rel in remote_files:
                yield FakeResponse(200, remote_files[rel])
            else:
                yield FakeResponse(404)

    try:
        result = catalog_sync.sync_from_github(tmp_path, client=FakeHTTP())
        assert result['new_icons'] == 1
        assert 'site-mappings.json' in result['updated_files']
        assert sites.resolve_site('custom-tracker.example', {})['id'] == 'custom:demo'
        assert sites.site_icon('custom:demo') == '/api/catalog/icons/demo-sync-icon.png'
        assert site_profiles.reference_profile({'id': 'custom:demo', 'hosts': []})['group'] == 'head'
        assert 'demosyncgrp' in releases.GROUPS
    finally:
        sites.reload_catalog(pt_depiler=orig_catalog, site_mappings=orig_mappings)
        qb_labels.reload_names()
        site_profiles.reload_profiles(orig_profiles)
        releases.reload_releases(orig_releases)


def test_server_plan_cleanup_validation_loc_and_connection_reset(tmp_path, monkeypatch):
    monkeypatch.setenv('QBCLEAN_DATA', str(tmp_path / 'data'))
    from qbclean import server
    importlib.reload(server)
    client = TestClient(server.app)
    token = client.get('/api/bootstrap').json()['token']
    headers = {'X-Local-Token': token}

    # Validation error preserves non-Connection schema field names while hiding input.
    bad = client.post('/api/site-profiles', headers=headers, json={'site_id': '', 'group': 'BAD GROUP'})
    assert bad.status_code == 422
    locs = [e['loc'] for e in bad.json()['detail']]
    assert any('site_id' in loc or 'group' in loc for loc in locs)
    assert 'BAD GROUP' not in bad.text

    # Changing SSH host clears old fingerprint; reset-fingerprint clears it explicitly.
    r1 = client.post('/api/connection', headers=headers, json={
        'ssh_enabled': True, 'ssh_host': 'nas1.local', 'ssh_port': 22, 'ssh_username': 'u', 'ssh_fingerprint': 'SHA256:abc',
    })
    assert r1.status_code == 200 and r1.json()['connection']['ssh_fingerprint'] == 'SHA256:abc'
    r2 = client.post('/api/connection', headers=headers, json={
        'ssh_enabled': True, 'ssh_host': 'nas2.local', 'ssh_port': 22, 'ssh_username': 'u', 'ssh_fingerprint': 'SHA256:abc',
    })
    assert r2.status_code == 200 and r2.json()['connection']['ssh_fingerprint'] == ''
    server.state.connection.ssh_fingerprint = 'SHA256:xyz'
    r3 = client.post('/api/ssh/reset-fingerprint', headers=headers)
    assert r3.status_code == 200 and r3.json()['connection']['ssh_fingerprint'] == ''


def test_torrent_add_batch_tags_and_batch_trackers_routes(tmp_path, monkeypatch):
    import base64
    monkeypatch.setenv('QBCLEAN_DATA', str(tmp_path / 'data'))
    from qbclean import server
    importlib.reload(server)
    server.state.connection = Connection(
        qb_enabled=True, qb_url='http://qb.local:8080',
        transmission_enabled=True, transmission_url='http://tr.local:9091/transmission/rpc',
    )
    calls = []

    class FakeQB:
        def __init__(self, conn):
            self.conn = conn

        def close(self):
            pass

        def add_torrents(self, **kw):
            calls.append(('qb_add', kw))
            return {'added': len(kw['urls']) + len(kw['files'])}

        def update_tags(self, hashes, **kw):
            calls.append(('qb_tags', hashes, kw))
            return {'updated': len(hashes)}

        def replace_tracker(self, hashes, find, replace):
            calls.append(('qb_tr_replace', hashes, find, replace))
            return {'updated_tasks': len(hashes), 'updated_trackers': len(hashes)}

        def add_trackers(self, hashes, urls):
            calls.append(('qb_tr_add', hashes, urls))
            return {'updated_tasks': len(hashes), 'updated_trackers': len(hashes) * len(urls)}

    class FakeTR:
        def __init__(self, conn):
            self.conn = conn

        def close(self):
            pass

        def add_torrents(self, **kw):
            calls.append(('tr_add', kw))
            return {'added': len(kw['urls']) + len(kw['files'])}

        def update_labels(self, hashes, **kw):
            calls.append(('tr_tags', hashes, kw))
            return {'updated': len(hashes)}

        def replace_tracker(self, hashes, find, replace):
            calls.append(('tr_tr_replace', hashes, find, replace))
            return {'updated_tasks': len(hashes), 'updated_trackers': len(hashes)}

        def add_trackers(self, hashes, urls):
            calls.append(('tr_tr_add', hashes, urls))
            return {'updated_tasks': len(hashes), 'updated_trackers': len(hashes) * len(urls)}

    monkeypatch.setattr(server, 'QBClient', FakeQB)
    monkeypatch.setattr(server, 'TransmissionClient', FakeTR)
    client = TestClient(server.app)
    token = client.get('/api/bootstrap').json()['token']
    headers = {'X-Local-Token': token}

    # Add magnet + .torrent file to qBittorrent
    r_add = client.post('/api/torrents/add', headers=headers, json={
        'downloader': 'qb',
        'urls': ['magnet:?xt=urn:btih:' + 'a' * 40],
        'files': [{'name': 'demo.torrent', 'content_base64': base64.b64encode(b'd4:infod4:name4:testee').decode()}],
        'save_path': '/downloads',
        'category': 'movies',
        'tags': ['保种'],
        'paused': True,
    })
    assert r_add.status_code == 200 and r_add.json()['added'] == 2

    # Batch replace tag across both qB and Transmission hashes
    qb_h = 'a' * 40
    tr_h = 'tr:' + 'b' * 40
    r_tags = client.post('/api/torrents/tags', headers=headers, json={
        'hashes': [qb_h, tr_h], 'action': 'replace', 'old_tag': '旧标签', 'new_tag': '新标签', 'category': '保种分类',
    })
    assert r_tags.status_code == 200 and r_tags.json()['updated'] == 2

    # Batch replace tracker domain across both clients
    r_tr = client.post('/api/torrents/trackers', headers=headers, json={
        'hashes': [qb_h, tr_h], 'action': 'replace', 'find': 'old.tracker.test', 'replace': 'new.tracker.test',
    })
    assert r_tr.status_code == 200 and r_tr.json()['updated_tasks'] == 2 and r_tr.json()['updated_trackers'] == 2
    assert any(c[0] == 'qb_tr_replace' for c in calls) and any(c[0] == 'tr_tr_replace' for c in calls)


def test_batch_move_expands_shared_siblings_and_guards_cross_client(tmp_path, monkeypatch):
    monkeypatch.setenv('QBCLEAN_DATA', str(tmp_path / 'data'))
    from qbclean import server
    importlib.reload(server)
    h1, h2 = 'a' * 40, 'b' * 40
    server.state.connection = Connection(
        qb_enabled=True, qb_url='http://qb.local:8080',
        transmission_enabled=True, transmission_url='http://tr.local:9091/transmission/rpc',
    )
    server.store_snapshot({
        'captured_at': 1000, 'version': 'v5.0', 'files_complete': True, 'demo': False,
        'torrents': [
            {'hash': h1, 'name': 'Shared Movie', 'save_path': '/downloads/a', 'size': 100, 'progress': 1, 'state': 'uploading', 'client_id': 'qb'},
            {'hash': h2, 'name': 'Shared Movie', 'save_path': '/downloads/a', 'size': 100, 'progress': 1, 'state': 'uploading', 'client_id': 'qb'},
        ],
        'files': {h1: [{'name': 'movie.mkv', 'size': 100}], h2: [{'name': 'movie.mkv', 'size': 100}]},
        'trackers': [{'id': 't1', 'host': 'a.pt', 'hashes': [h1]}, {'id': 't2', 'host': 'b.pt', 'hashes': [h2]}],
        'details': {}, 'detail_errors': {}, 'disk': None,
    })
    moved_calls = []

    class FakeQB:
        def __init__(self, conn):
            pass

        def close(self):
            pass

        def set_location(self, hashes, location):
            moved_calls.append((hashes, location))
            return {'moved': len(hashes)}

    monkeypatch.setattr(server, 'QBClient', FakeQB)
    client = TestClient(server.app)
    token = client.get('/api/bootstrap').json()['token']
    headers = {'X-Local-Token': token}

    # Reject root target
    bad = client.post('/api/torrents/move', headers=headers, json={'hashes': [h1], 'location': '/'})
    assert bad.status_code == 400

    # Selecting only h1 automatically expands to include shared sibling h2
    ok = client.post('/api/torrents/move', headers=headers, json={'hashes': [h1], 'location': '/downloads/archive'})
    assert ok.status_code == 200
    body = ok.json()
    assert body['moved'] == 2 and body['expanded_shared'] == 1
    assert moved_calls == [([h1, h2], '/downloads/archive')]

    # Reject simultaneous cross-client physical move
    cross = client.post('/api/torrents/move', headers=headers, json={
        'hashes': [h1, 'tr:' + h2], 'location': '/downloads/archive', 'include_shared': False, 'move_files': True,
    })
    assert cross.status_code == 400


