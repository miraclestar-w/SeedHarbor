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
