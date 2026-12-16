import importlib
import json
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def context(tmp_path, monkeypatch):
    monkeypatch.setenv("QBCLEAN_DATA", str(tmp_path))
    from qbclean import server
    importlib.reload(server)
    with TestClient(server.app) as client:
        token = client.get("/api/bootstrap").json()["token"]
        yield server, client, {"X-Local-Token": token}


def test_reject_cross_site_and_no_token(context):
    _, client, headers = context
    assert client.post("/api/refresh", json={}).status_code == 403
    assert client.get("/api/data", headers={**headers, "Origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/bootstrap", headers={"Host": "evil.example"}).status_code == 403


def test_passwords_not_persisted_or_returned(context):
    server, client, headers = context
    r = client.post("/api/connection", headers=headers, json={"qb_url": "http://test", "qb_password": "private-qb", "ssh_password": "private-ssh"})
    assert r.status_code == 200
    assert "private" not in (server.DATA / "connection.json").read_text()
    assert "private" not in client.get("/api/bootstrap").text
    assert server.state.connection.qb_password == "private-qb"


def test_execute_requires_valid_one_time_plan_and_confirmation(context):
    _, client, headers = context
    assert client.post("/api/execute", headers=headers, json={"plan_id": "missing", "confirmation": "yes"}).status_code == 400
    assert client.post("/api/execute", headers=headers, json={"plan_id": "missing", "confirmation": "确认清理"}).status_code == 400


def test_mutations_blocked_during_job(context):
    server, client, headers = context
    server.state.job = {"status": "running"}
    assert client.post("/api/policy", headers=headers, json={}).status_code == 409
    assert client.post("/api/connection", headers=headers, json={}).status_code == 409


def test_desktop_shutdown_blocks_new_jobs_and_settings(context):
    server, client, headers = context
    from qbclean.desktop import reserve_shutdown
    assert reserve_shutdown(server.state)
    assert client.post('/api/refresh', headers=headers, json={}).status_code == 409
    assert client.post('/api/policy', headers=headers, json={}).status_code == 409
    assert client.post('/api/connection', headers=headers, json={}).status_code == 409


def test_no_real_requests_for_page_load(context):
    _, client, _ = context
    response = client.get("/")
    assert response.status_code == 200
    assert 'frame-ancestors' in response.headers["content-security-policy"]
    assert client.get("/static/app.js").status_code == 200


def test_site_directory_persists_without_tasks_and_rejects_stale_edits(context):
    server, client, headers = context
    path = '/api/site-manager'
    initial = client.get(path, headers=headers).json()
    assert initial['sites'] == []
    catalog = next(row for row in initial['catalog'] if row['id'] == 'ptd:cspt')
    payload = {'revision': initial['revision'], 'sites': [
        {'name': catalog['name'], 'site_id': catalog['id'], 'homepage': catalog['homepage']},
        {'name': '演示', 'homepage': 'https://demo.example/', 'category': '电影', 'note': '测试'},
    ]}
    first = client.post(path, headers=headers, json=payload).json()
    assert first['sites'][1]['site_id'].startswith('local:')
    assert server.State().site_directory == first
    assert client.post(path, headers=headers, json=payload).status_code == 409
    assert client.get('/api/site-profiles', headers=headers).json()['directory'] == first
    first['sites'].reverse()
    first['sites'][0].update(enabled=False, name='已编辑')
    second = client.post(path, headers=headers, json=first).json()
    assert second['sites'] == first['sites']
    assert second['revision'] != first['revision']
    assert client.post(path, headers=headers, json={**second, 'sites': []}).json()['sites'] == []


@pytest.mark.parametrize('invalid', [
    {'homepage': 'javascript:alert(1)'}, {'homepage': 'https://test.example/?key=private'},
    {'homepage': 'https://private@test.example/'}, {'homepage': 'https://TEST.example:443'},
    {'homepage': 'https://test.example:99999'}, {'site_id': 'ptd:missing-site'},
    {'site_id': 'ptd:cspt'}, {'name': '   '}, {'homepage': ''},
])
def test_site_directory_invalid_batch_is_atomic(context, invalid):
    server, client, headers = context
    initial = server.state.site_directory
    payload = {'revision': initial['revision'], 'sites': [
        {'site_id': 'ptd:cspt', 'name': 'A', 'homepage': 'https://test.example/'},
        {'name': 'B', 'homepage': 'https://b.example', **invalid},
    ]}
    response = client.post('/api/site-manager', headers=headers, json=payload)
    assert response.status_code in (400, 422)
    assert 'private' not in response.text
    assert server.state.site_directory == initial
    assert not (server.DATA / 'site-directory.json').exists()


def test_site_directory_preserves_observed_sites_and_protection(context):
    from test_engine import fixture_snapshot
    from qbclean.models import SiteRule
    server, client, headers = context
    server.state.snapshot = fixture_snapshot()
    server.state.policy.sites['a.pt'] = SiteRule(mode='keep')
    before = server.state.policy.model_dump()
    site = {'name': 'A', 'site_id': 'a.pt', 'enabled': False}
    path = '/api/site-manager'
    result = client.post(path, headers=headers, json={'revision': '', 'sites': [site]}).json()
    assert result['sites'][0]['site_id'] == 'a.pt'
    server.state.snapshot = None
    assert client.post(path, headers=headers, json=result).status_code == 200
    assert server.state.policy.model_dump() == before


def test_mapping_save_returns_migrated_rules_and_retains_disk(context):
    from test_sites import paired
    from qbclean.models import Policy, SiteRule
    server, client, headers = context
    server.state.snapshot = paired()
    server.state.policy = Policy(sites={"ptd:cspt": SiteRule(mode="keep")})
    server.state.plans = {"old": {}}
    value = server.state.policy.model_dump()
    value["aliases"]["tracker.cspt.cc"] = "自定义站点"
    r = client.post("/api/policy", headers=headers, json=value)
    assert r.status_code == 200
    assert r.json()["policy"]["sites"]["alias:自定义站点"]["mode"] == "keep"
    assert r.json()["policy"]["sites"]["ptd:cspt"]["mode"] == "keep"
    assert server.state.snapshot["disk"] is not None
    assert server.state.plans == {}


def test_manual_station_confirmation_survives_restart_and_new_task(context):
    from test_sites import paired
    server, client, headers = context
    server.state.snapshot = paired()
    server.state.snapshot['trackers'][1]['host'] = 'unknown.example'
    server.save('snapshot.json', server.state.snapshot)
    response = client.post('/api/policy', headers=headers, json={'aliases': {'unknown.example': 'ptd:cspt'}})
    assert response.status_code == 200
    restarted = server.State()
    from qbclean.sites import resolve_site
    assert resolve_site('unknown.example', restarted.policy.aliases)['id'] == 'ptd:cspt'


def test_chinese_confirmation_persists_without_mutating_snapshot(context):
    from test_sites import paired
    from qbclean.media import parse_title
    server, client, headers = context
    server.state.snapshot = paired()
    server.state.snapshot['torrents'][0]['name'] = 'The.Matrix.1999.1080p'
    key = parse_title('The.Matrix.1999.1080p')['key']
    before = json.dumps(server.state.snapshot, sort_keys=True)
    r = client.post('/api/media/confirm', headers=headers, json={'key': key, 'title': '黑客帝国'})
    assert r.status_code == 200
    assert json.dumps(server.state.snapshot, sort_keys=True) == before
    assert server.State().media_overrides[key]['title'] == '黑客帝国'


def test_mapping_reuses_file_and_media_caches_but_updates_rules(context, monkeypatch):
    from test_sites import paired
    from qbclean.models import Policy
    server, client, headers = context
    server.state.snapshot = paired()
    initial = client.get('/api/data', headers=headers).json()
    def unexpected(*args, **kwargs):
        raise AssertionError('mapping save must not rebuild unchanged file references or media titles')
    monkeypatch.setattr(server, 'prepare_structure', unexpected)
    monkeypatch.setattr(server, 'annotate', unexpected)
    r = client.post('/api/policy', headers=headers, json={'aliases': {'tracker.cspt.cc': '新站名'}})
    assert r.status_code == 200
    patch = client.get('/api/data', params={'scope': 'policy', 'revision': initial['revision']}, headers=headers).json()
    assert patch['partial'] is True
    assert 'disk_files' not in patch
    assert any('alias:新站名' in t['sites'] for t in patch['task_updates'])
    assert server.data()['disk_files'] == initial['disk_files']
    assert server.data()['tasks'][0]['media'] == initial['tasks'][0]['media']


def test_scope_and_snapshot_changes_invalidate_partial_views(context):
    from test_sites import paired
    server, client, headers = context
    server.state.snapshot = paired()
    initial = client.get('/api/data', headers=headers).json()
    r = client.post('/api/policy', headers=headers, json={'extra_roots': ['/history']})
    assert r.json()['paths_changed'] is True
    changed = client.get('/api/data', params={'scope': 'policy', 'revision': initial['revision']}, headers=headers).json()
    assert not changed.get('partial') and changed['disk_scanned'] is True
    assert changed['cache']['disk_scope_pending'] == ['/history']
    assert '/history' in changed['roots']
    assert changed['revision'] != initial['revision']
    server.store_snapshot(paired())
    again = client.get('/api/data', params={'scope': 'policy', 'revision': changed['revision']}, headers=headers).json()
    assert not again.get('partial') and again['disk_scanned'] is True


def test_media_confirmation_invalidates_only_media_cache(context):
    from test_sites import paired
    server, client, headers = context
    server.state.snapshot = paired()
    server.state.snapshot['torrents'][0]['name'] = 'The.Matrix.1999.1080p'
    before = client.get('/api/data', headers=headers).json()
    key = before['tasks'][0]['media']['key']
    structure = server.state.structure_cache
    client.post('/api/media/confirm', headers=headers, json={'key': key, 'title': '黑客帝国'})
    after = client.get('/api/data', headers=headers).json()
    assert after['tasks'][0]['media']['title'] == '黑客帝国'
    assert server.state.structure_cache is structure


def test_label_sync_preserves_scan_and_manual_policy(context, monkeypatch):
    import copy
    from test_sites import paired
    from qbclean.models import Policy, SiteRule
    server, client, headers = context
    snapshot = paired()
    server.state.snapshot = snapshot
    server.state.policy = Policy(aliases={'tracker.cspt.cc': 'ptd:cspt'}, sites={'ptd:cspt': SiteRule(mode='keep')})
    fresh = copy.deepcopy(snapshot)
    fresh['torrents'][0].update(name='中文显示名称', tags='站点/财神, 保种', category='电影')
    fresh['qb_metadata'] = {'tags': ['站点/财神', '保种', '空标签'], 'categories': {'电影': {}}, 'synced_at': 123}
    fresh['files'], fresh['disk'] = {}, None
    from qbclean.qbit import QBClient
    class FakeQB(QBClient):
        def __init__(self, *args): pass
        def overview(self): return copy.deepcopy(fresh)
        def infos(self): return fresh['torrents']
        def files(self, h): return snapshot['files'][h]
        def trackers(self, h): return []
        def close(self): pass
    monkeypatch.setattr(server, 'QBClient', FakeQB)
    monkeypatch.setattr(server, 'start_job', lambda title, work, **kwargs: (work(lambda *args: None) or {'status': 'done'}))
    response = client.post('/api/sync-labels', headers=headers, json={})
    assert response.status_code == 200
    assert server.state.snapshot['disk']['files'] == snapshot['disk']['files']
    assert server.state.snapshot['files'] == snapshot['files']
    assert server.state.snapshot['torrents'][0]['name'] == '中文显示名称'
    assert server.state.policy.sites['ptd:cspt'].mode == 'keep'
    assert server.state.policy.aliases == {'tracker.cspt.cc': 'ptd:cspt'}
    assert server.state.snapshot['qb_metadata']['tags'][-1] == '空标签'
    fresh['torrents'].pop()
    prior = server.state.snapshot
    response = client.post('/api/sync-labels', headers=headers, json={})
    assert response.status_code == 200
    assert len(server.state.snapshot['torrents']) == 1
    assert len(server.state.snapshot['files']) == 1
    assert server.state.snapshot['disk']['files'] == prior['disk']['files']


def test_local_snapshot_and_nas_cache_survive_restart_without_requests(context):
    from test_engine import fixture_snapshot
    server, client, headers = context
    snapshot = fixture_snapshot()
    snapshot['disk']['scanned_at'] = 123
    server.store_snapshot(snapshot)
    restarted = server.State()
    assert restarted.snapshot['files'] == snapshot['files']
    assert restarted.disk_cache['scanned_at'] == 123
    assert client.get('/api/data', headers=headers).json()['cache']['files_cached'] == 2


def test_failed_sync_preserves_last_successful_snapshot(context, monkeypatch):
    from test_engine import fixture_snapshot
    server, _, _ = context
    snapshot = fixture_snapshot()
    server.store_snapshot(snapshot)
    class Offline:
        def __init__(self, *_): pass
        def overview(self): raise RuntimeError('offline')
        def close(self): pass
    monkeypatch.setattr(server, 'QBClient', Offline)
    with pytest.raises(RuntimeError):
        server.sync_qb(lambda *a: None, include_details=True)
    assert server.state.snapshot is snapshot
    assert server.State().snapshot['files'] == snapshot['files']


def test_background_preview_reports_progress_and_locks_changes_without_deletion(context, monkeypatch):
    import threading
    import time
    from test_engine import fixture_snapshot, A
    server, client, headers = context
    server.store_snapshot(fixture_snapshot(False))
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    original = server.checked_plan
    def waiting(snapshot, policy, selection, connection, progress=None):
        progress(1, 3, '通过 SSH 核对 12 个保留任务路径')
        started.set()
        assert release.wait(5)
        try:
            return original(snapshot, policy, selection, connection, progress)
        finally:
            finished.set()
    monkeypatch.setattr(server, 'checked_plan', waiting)
    response = client.post('/api/preview', headers=headers, json={'hashes': [A]})
    assert response.status_code == 200 and started.wait(2)
    try:
        job = client.get('/api/job', headers=headers).json()
        assert job['status'] == 'running' and job['kind'] == 'preview'
        assert job['done'] == 1 and '12 个' in job['message']
        assert client.post('/api/refresh', headers=headers).status_code == 409
        assert client.post('/api/preview', headers=headers, json={'hashes': [A]}).status_code == 409
    finally:
        release.set()
    assert finished.wait(3)
    for _ in range(100):
        job = client.get('/api/job', headers=headers).json()
        if job['status'] != 'running': break
        time.sleep(.01)
    assert job['status'] == 'done'
    prepared = client.get('/api/plan/' + job['result_id'], headers=headers).json()
    assert prepared['hashes'] == [A]
    assert len(server.state.snapshot['torrents']) == 2 and server.state.report is None


def test_background_preview_failure_returns_error_without_result_or_mutation(context):
    import time
    from test_engine import fixture_snapshot
    server, client, headers = context
    server.store_snapshot(fixture_snapshot(False))
    client.post('/api/preview', headers=headers, json={'hashes': ['c' * 40]})
    for _ in range(100):
        job = client.get('/api/job', headers=headers).json()
        if job['status'] != 'running': break
        time.sleep(.01)
    assert job['status'] == 'error' and '变化' in job['message']
    assert 'result_id' not in job and not server.state.plans
    assert server.state.report is None


@pytest.mark.parametrize('downloader', ['qb', 'transmission'])
def test_sync_active_download_progress_clears_stale_flag_and_reuses_other_details(context, monkeypatch, downloader):
    import copy
    import time
    from test_engine import fixture_snapshot
    from qbclean.qbit import task_fingerprint
    from qbclean.torrent_reader import TorrentReader
    server, client, headers = context
    snapshot = fixture_snapshot(shared=False)
    if downloader == 'transmission':
        old_hash = snapshot['torrents'][0]['hash']
        new_hash = 'tr:' + old_hash
        snapshot['torrents'][0].update(hash=new_hash, client_id=downloader)
        snapshot['files'][new_hash] = snapshot['files'].pop(old_hash)
        snapshot['trackers'][0]['hashes'] = [new_hash]
    active, other = [t['hash'] for t in snapshot['torrents']]
    snapshot['torrents'][0].update(progress=.4, state='downloading')
    snapshot['disk']['scanned_at'] = 123
    snapshot.update(needs_refresh=True, files_complete=False, refresh_reason='旧的待同步原因')
    snapshot['details'] = {active: [], other: []}
    snapshot['file_checked_at'] = {h: time.time() for h in (active, other)}
    snapshot['tracker_checked_at'] = dict(snapshot['file_checked_at'])
    server.store_snapshot(snapshot)
    calls = []
    class ActiveDownloader(TorrentReader):
        def overview(self): return copy.deepcopy(snapshot)
        def infos(self):
            rows = copy.deepcopy(snapshot['torrents'])
            rows[0]['progress'] += .05
            rows[1]['uploaded'] += 100
            return rows
        def files(self, h):
            calls.append(('files', h))
            return snapshot['files'][h]
        def trackers(self, h):
            calls.append(('trackers', h))
            return []
        def close(self): pass
    reader = ActiveDownloader()
    monkeypatch.setattr(server, 'downloader_client', lambda: reader)
    for _ in range(2):
        server.sync_qb(lambda *a: None)
        result = server.state.snapshot
        assert not result['needs_refresh'] and result['files_complete']
        assert not result['refresh_reason'] and not result['detail_errors']
        assert result['sync_stats']['files_reused'] == 1
        assert result['sync_stats']['files_fetched'] == 1
        assert result['disk'] is snapshot['disk']
        assert task_fingerprint(reader.infos(), exact_progress=True) != task_fingerprint(result['torrents'], exact_progress=True)
        snapshot = result
    assert calls == [('files', active), ('trackers', active)] * 2
    response = client.get('/api/data', headers=headers).json()
    assert response['files_complete'] and not response['cache']['needs_refresh']
    assert not response['cache']['refresh_reason']


@pytest.mark.parametrize('change', ['added', 'removed', 'save_path', 'content_path', 'download_path',
                                    'size', 'name', 'added_on', 'edit_date', 'state', 'completion'])
def test_sync_still_invalidates_real_task_or_reference_changes(context, monkeypatch, change):
    import copy
    from test_engine import fixture_snapshot
    from qbclean.models import Selection
    from qbclean.torrent_reader import TorrentReader
    server, client, headers = context
    snapshot = fixture_snapshot()
    snapshot['torrents'][0].update(progress=.5, state='downloading')
    server.store_snapshot(snapshot)
    class ChangedDownloader(TorrentReader):
        def overview(self): return copy.deepcopy(snapshot)
        def infos(self):
            rows = copy.deepcopy(snapshot['torrents'])
            if change == 'added': rows.append({**rows[1], 'hash': 'c' * 40})
            elif change == 'removed': rows.pop()
            elif change == 'completion': rows[0]['progress'] = 1
            elif change == 'state': rows[0]['state'] = 'moving'
            elif change in ('size', 'added_on', 'edit_date'): rows[0][change] = rows[0].get(change, 0) + 1
            else: rows[0][change] = '/changed'
            return rows
        def files(self, h): return snapshot['files'][h]
        def trackers(self, h): return []
        def close(self): pass
    monkeypatch.setattr(server, 'downloader_client', ChangedDownloader)
    server.sync_qb(lambda *a: None)
    result = server.state.snapshot
    assert result['needs_refresh'] and not result['files_complete']
    assert result['refresh_reason'] == result['detail_errors']['changed']
    response = client.get('/api/data', headers=headers).json()
    assert response['cache']['refresh_reason'] == result['refresh_reason']
    assert client.post('/api/plan', headers=headers, json=Selection().model_dump()).status_code == 400


def test_cached_tracker_failure_is_not_a_new_observation(context):
    from test_engine import fixture_snapshot, A
    server, _, _ = context
    snapshot = fixture_snapshot()
    snapshot['details'] = {A: [{'host': 'a.pt', 'status': 4}]}
    snapshot['tracker_checked_at'] = {A: 1000}
    server.record_observations(snapshot)
    snapshot['captured_at'] = 100000
    server.record_observations(snapshot)
    assert server.state.observations[A+'|a.pt']['count'] == 1
    assert server.state.observations[A+'|a.pt']['last'] == 1000
    snapshot['tracker_checked_at'][A] = 90000
    server.record_observations(snapshot)
    assert server.state.observations[A+'|a.pt']['count'] == 2


def test_scope_change_retains_old_statistics_and_marks_only_added_range_pending(context):
    from test_engine import fixture_snapshot
    server, client, headers = context
    server.store_snapshot(fixture_snapshot())
    before = server.state.disk_cache
    client.post('/api/policy', headers=headers, json={'extra_roots': ['/history']})
    assert server.state.snapshot['disk']['files'] == before['files']
    assert server.state.snapshot['disk_scope_pending'] == ['/history']
    assert server.state.disk_cache is before
    assert server.State().disk_cache['files'] == before['files']


def test_connection_change_drops_all_cache_to_prevent_cross_host_reuse(context):
    from test_engine import fixture_snapshot
    server, client, headers = context
    server.store_snapshot(fixture_snapshot())
    response = client.post('/api/connection', headers=headers, json={'qb_url': 'http://different:8080'})
    assert response.status_code == 200
    assert server.State().snapshot is None and server.State().disk_cache is None


def test_refresh_reuses_persisted_details_and_disk_without_detail_requests(context, monkeypatch):
    import copy
    import time
    from test_engine import fixture_snapshot, A, B
    from qbclean.qbit import QBClient
    server, client, headers = context
    snapshot = fixture_snapshot()
    snapshot['details'] = {A: [], B: []}
    snapshot['file_checked_at'] = {A: time.time(), B: time.time()}
    snapshot['tracker_checked_at'] = dict(snapshot['file_checked_at'])
    snapshot['disk']['scanned_at'] = 123
    server.store_snapshot(snapshot)
    server.state = server.State()
    headers = {'X-Local-Token': server.state.token}
    class QB(QBClient):
        def __init__(self, *_): pass
        def overview(self): return copy.deepcopy(snapshot)
        def files(self, h): pytest.fail('cached files must not be requested')
        def trackers(self, h): pytest.fail('cached tracker status must not be requested')
        def infos(self): pytest.fail('no duplicate summary check when no details were fetched')
        def close(self): pass
    monkeypatch.setattr(server, 'QBClient', QB)
    monkeypatch.setattr(server, 'start_job', lambda title, work, **kwargs: (work(lambda *args: None) or {'status': 'done'}))
    response = client.post('/api/refresh', headers=headers, json={})
    assert response.status_code == 200
    data = client.get('/api/data', headers=headers).json()
    assert data['files_complete'] and data['disk_scanned']
    assert data['cache']['sync_stats']['files_reused'] == 2
    assert data['cache']['disk_scanned_at'] == 123
    assert server.State().snapshot['files'] == snapshot['files']


def test_resource_station_preferences_are_saved_without_rebuilding_data(context, monkeypatch):
    server, client, headers = context
    before=server.state.policy.model_dump()
    monkeypatch.setattr(server, 'data', lambda: pytest.fail('saving a filter should not analyze all files'))
    result=client.post('/api/resource-sites',headers=headers,json={'sites':['a.pt','b.pt']})
    assert result.status_code==200
    saved=server.State().policy
    assert saved.resource_keep_sites==['a.pt','b.pt']
    assert saved.model_dump(exclude={'resource_keep_sites'})=={k:v for k,v in before.items() if k!='resource_keep_sites'}


def test_named_filters_persist_update_and_delete_without_nas_or_policy_changes(context, monkeypatch):
    server, client, headers = context
    before = server.state.policy.model_dump()
    monkeypatch.setattr(server, 'NASClient', lambda *_: pytest.fail('presets must stay local'))
    value = {'name': '  主力站  ', 'filters': {'kind': 'partial', 'keep_sites': ['a.pt'], 'site_hosts': {'a.pt': ['a.pt']},
             'resource_filters': {'amount': {'min': 1024}}, 'resource_sort': [{'field': 'amount', 'dir': 'desc'}]}}
    response = client.post('/api/filter-presets', headers=headers, json=value)
    assert response.status_code == 200
    item = response.json()
    assert item['name'] == '主力站'
    assert server.State().filter_presets[item['id']]['filters']['kind'] == 'reuse'
    assert server.State().filter_presets[item['id']]['filters']['resource_filters']['amount']['min'] == 1024
    changed = client.post('/api/filter-presets', headers=headers, json={**item, 'name': '电影主力站'})
    assert changed.status_code == 200
    assert len(client.get('/api/filter-presets', headers=headers).json()['presets']) == 1
    assert server.state.policy.model_dump() == before
    assert client.delete('/api/filter-presets/' + item['id'], headers=headers).status_code == 200
    assert server.State().filter_presets == {}


def test_invalid_or_missing_presets_rejected(context):
    _, client, headers = context
    assert client.post('/api/filter-presets', headers=headers, json={'name': ' ', 'filters': {}}).status_code == 422
    assert client.post('/api/filter-presets', headers=headers, json={'id': 'a'*32, 'name': 'missing', 'filters': {}}).status_code == 404
    assert client.delete('/api/filter-presets/' + 'a'*32, headers=headers).status_code == 404


def test_protected_plan_requires_additional_server_confirmation(context, monkeypatch):
    from test_engine import fixture_snapshot, A
    from qbclean.models import Policy, SiteRule
    server, client, headers = context
    server.state.snapshot = fixture_snapshot(False)
    server.state.policy = Policy(sites={'a.pt': SiteRule(mode='keep')})
    p = client.post('/api/plan', headers=headers, json={'hashes': [A], 'allow_protected': True}).json()
    assert p['overridden_tasks'][0]['hash'] == A
    requested = {'plan_id': p['id'], 'confirmation': '确认清理'}
    assert client.post('/api/execute', headers=headers, json=requested).status_code == 400
    assert p['id'] in server.state.plans
    called = []
    monkeypatch.setattr(server, 'execute_plan', lambda plan, progress, confirmed, scope_confirmed: called.append(confirmed))
    monkeypatch.setattr(server, 'start_job', lambda title, work, **kwargs: (work(lambda *a: None) or {'status': 'done'}))
    assert client.post('/api/execute', headers=headers, json={**requested, 'confirm_protected': True}).status_code == 200
    assert called == [True] and p['id'] not in server.state.plans


def test_site_profile_changes_persist_without_changing_policy_or_plan(context):
    from test_sites import paired
    server, client, headers = context
    server.state.snapshot = paired()
    before = server.state.policy.model_dump()
    server.state.plans={'keep': {'id':'keep'}}
    ident=client.get('/api/data',headers=headers).json()['sites'][0]['id']
    response=client.post('/api/site-profiles',headers=headers,json={'site_id':ident,'group':'potential','note':'观察'})
    assert response.status_code==200
    assert response.json()['profiles'][ident]['manual']
    assert server.State().site_profiles[ident]['group']=='potential'
    assert server.state.policy.model_dump()==before and 'keep' in server.state.plans
    client.post('/api/site-profiles',headers=headers,json={'site_id':ident,'group':'auto'})
    assert not client.get('/api/site-profiles',headers=headers).json()['profiles'][ident]['manual']
    assert client.post('/api/site-profiles',headers=headers,json={'site_id':'missing','group':'head'}).status_code==404


def test_status_get_and_busy_check_never_contact_nas_or_qb(context, monkeypatch):
    server, client, headers = context
    def forbidden(*_): raise AssertionError('must not connect')
    monkeypatch.setattr(server,'QBClient',forbidden);monkeypatch.setattr(server,'NASClient',forbidden)
    assert client.get('/api/connection/status',headers=headers).json()['qb']['status']=='unknown'
    server.state.job={'status':'running'}
    assert client.post('/api/connection/check',headers=headers).json()['deferred']


def test_transmission_credentials_are_memory_only_and_preserved_when_blank(context):
    server, client, headers = context
    value = {'qb_url': 'http://test', 'transmission_url': 'http://test/transmission/rpc', 'transmission_enabled': True, 'transmission_username': 'test', 'transmission_password': 'private-transmission'}
    assert client.post('/api/connection', headers=headers, json=value).status_code == 200
    assert 'private-transmission' not in client.get('/api/bootstrap').text
    assert 'private-transmission' not in (server.DATA / 'connection.json').read_text()
    value['transmission_password'] = ''
    client.post('/api/connection', headers=headers, json=value)
    assert server.state.connection.transmission_password == 'private-transmission'
    value['transmission_username'] = 'changed'
    client.post('/api/connection', headers=headers, json=value)
    assert server.state.connection.transmission_password == ''
    assert client.post('/api/connection', headers=headers, json={'qb_enabled': False}).status_code == 200
    assert client.post('/api/connection', headers=headers, json={'qb_enabled': True}).status_code == 400


def test_enabling_second_client_preserves_qb_cache_but_requires_combined_sync(context):
    from test_engine import fixture_snapshot, A
    server, client, headers = context
    snapshot = fixture_snapshot()
    server.store_snapshot(snapshot)
    server.state.connection.qb_url = 'http://test'
    value = server.state.connection.public()
    value['transmission_url'] = 'http://test/transmission/rpc'
    value['transmission_enabled'] = True
    response = client.post('/api/connection', headers=headers, json=value)
    assert response.status_code == 200
    assert server.state.snapshot['files'] == snapshot['files']
    assert server.state.snapshot['disk'] == snapshot['disk']
    assert server.state.snapshot['needs_refresh'] and not server.state.snapshot['files_complete']
    assert client.post('/api/plan', headers=headers, json={'hashes': [A]}).status_code == 400


def test_failed_second_client_does_not_publish_incomplete_combined_snapshot(context, monkeypatch):
    from test_engine import fixture_snapshot
    server, _, _ = context
    snapshot = fixture_snapshot()
    server.store_snapshot(snapshot)
    server.state.connection.transmission_enabled = True
    class FakeQB:
        def __init__(self, *_): pass
        def overview(self): return snapshot
        def close(self): pass
    class Offline(FakeQB):
        def overview(self): raise RuntimeError('offline')
    monkeypatch.setattr(server, 'QBClient', FakeQB)
    monkeypatch.setattr(server, 'TransmissionClient', Offline)
    with pytest.raises(RuntimeError): server.sync_qb(lambda *a: None)
    assert server.state.snapshot is snapshot
    assert server.State().snapshot['torrents'] == snapshot['torrents']


def test_unrelated_runtime_config_does_not_force_nas_rescan(context):
    from test_engine import fixture_snapshot
    from qbclean.models import Policy
    server, _, _ = context
    snapshot = fixture_snapshot()
    snapshot['protected_paths'] = ['/config/transmission', '/data/config']
    assert server.scan_excludes(snapshot, Policy()) == ['/data/config']


def test_resource_filter_kind_compatibility():
    from qbclean.models import ResourceFilterState
    for old in ('full', 'partial', 'reuse'):
        assert ResourceFilterState(kind=old).kind == 'reuse'
    assert ResourceFilterState(kind='unknown').kind == 'all'


def test_unmeasured_plan_requires_extra_confirmation_and_preserves_plan_on_rejection(context, monkeypatch):
    server, client, headers = context
    plan = {'id': 'scoped', 'unmeasured_files': ['/music/song.flac']}
    server.state.plans['scoped'] = plan
    called = []
    monkeypatch.setattr(server, 'execute_plan', lambda plan, progress, protected, scoped: called.append(scoped))
    monkeypatch.setattr(server, 'start_job', lambda title, work, **kwargs: (work(lambda *a: None) or {'status': 'done'}))
    request = {'plan_id': 'scoped', 'confirmation': '确认清理'}
    assert client.post('/api/execute', headers=headers, json=request).status_code == 400
    assert not called and 'scoped' in server.state.plans
    assert client.post('/api/execute', headers=headers, json={**request, 'confirm_unmeasured': True}).status_code == 200
    assert called == [True] and 'scoped' not in server.state.plans


def test_task_detail_uses_declared_files_with_sizes_not_synthetic_transmission_parts(context):
    from test_engine import fixture_snapshot, B
    server, client, headers = context
    snapshot = fixture_snapshot(False)
    snapshot['torrents'][1]['client_id'] = 'transmission'
    server.state.snapshot = snapshot
    r = client.get('/api/task/' + B, headers=headers)
    assert r.status_code == 200
    assert r.json()['files'] == [{'path': '/data/b.mkv', 'size': 100, 'refs': [B]}]


def test_release_group_mapping_persists_and_invalidates_partial_view_only(context):
    from test_engine import fixture_snapshot
    server, client, headers = context
    server.state.snapshot = fixture_snapshot()
    server.state.snapshot['torrents'][0]['name'] = 'Movie.2024.1080p-FRDS'
    first = client.get('/api/data', headers=headers).json()
    structure = server.state.structure_cache
    response = client.post('/api/release-groups', headers=headers, json={'group': 'frds', 'site_id': 'ptd:hdhome'})
    assert response.status_code == 200
    second = client.get('/api/data', params={'scope': 'policy', 'revision': first['revision']}, headers=headers).json()
    assert not second.get('partial')
    assert second['tasks'][0]['release']['sites'] == ['ptd:hdhome']
    assert server.state.structure_cache is structure
    assert json.loads((server.DATA / 'release-groups.json').read_text()) == {'frds': 'ptd:hdhome'}
    assert server.State().release_mappings == {'frds': 'ptd:hdhome'}
    assert client.post('/api/release-groups', headers=headers, json={'group': 'FRDS', 'site_id': ''}).status_code == 200
    assert client.get('/api/data', headers=headers).json()['tasks'][0]['release']['sites'] == []
    assert client.post('/api/release-groups', headers=headers, json={'group': 'FRDS', 'reset': True}).status_code == 200
    assert client.get('/api/data', headers=headers).json()['tasks'][0]['release']['sites'] == ['ptd:keepfrds']
    assert client.post('/api/release-groups', headers=headers, json={'group': 'FRDS', 'site_id': 'unknown'}).status_code == 400
    assert client.post('/api/release-groups', headers=headers, json={'group': 'NoSuchGroup'}).status_code == 404
    assert client.post('/api/release-groups', headers=headers, json={'group': '../unsafe'}).status_code == 422


def test_personal_tiers_persist_reorder_and_protect_in_use_groups(context):
    from test_sites import paired
    server, client, headers = context
    server.state.snapshot = paired()
    before = server.state.policy.model_dump()
    server.state.plans = {'untouched': {'id': 'untouched'}}
    base = client.get('/api/site-profiles', headers=headers).json()
    builtin = [{k: g[k] for k in ('id', 'label', 'color')} for g in base['groups']]
    custom = {'id': 'custom:main', 'label': '我的主力', 'color': 'gold'}
    result = client.post('/api/profile-groups', headers=headers, json={'groups': [custom, *builtin]})
    assert result.status_code == 200
    assert result.json()['groups'][0]['label'] == '我的主力'
    assert server.State().profile_group_settings['order'][0] == 'custom:main'
    ident = next(iter(base['profiles']))
    result = client.post('/api/site-profiles', headers=headers,
                         json={'site_id': ident, 'group': 'custom:main', 'note': '常用'})
    profile = result.json()['profiles'][ident]
    assert (profile['rank'], profile['label'], profile['manual']) == (0, '我的主力', True)
    assert result.json()['references'][ident]['manual'] is False
    assert client.post('/api/profile-groups', headers=headers, json={'groups': builtin}).status_code == 409
    custom['label'] = '主力长期保留'
    assert client.post('/api/profile-groups', headers=headers, json={'groups': [custom, *builtin]}).status_code == 200
    assert client.get('/api/site-profiles', headers=headers).json()['profiles'][ident]['label'] == custom['label']
    assert client.post('/api/site-profiles', headers=headers, json={'site_id': ident, 'group': 'custom:missing'}).status_code == 400
    client.post('/api/site-profiles', headers=headers, json={'site_id': ident, 'group': 'auto'})
    assert client.post('/api/profile-groups', headers=headers, json={'groups': builtin}).status_code == 200
    assert server.state.policy.model_dump() == before and 'untouched' in server.state.plans


def test_personal_tiers_reject_duplicate_names_missing_builtins_and_bad_colors(context):
    server, client, headers = context
    base = client.get('/api/site-profiles', headers=headers).json()
    groups = [{k: g[k] for k in ('id', 'label', 'color')} for g in base['groups']]
    assert client.post('/api/profile-groups', headers=headers, json={'groups': groups[1:]}).status_code == 400
    assert client.post('/api/profile-groups', headers=headers, json={'groups': [*groups, groups[0]]}).status_code == 400
    duplicate = {'id': 'custom:duplicate', 'label': groups[0]['label'], 'color': 'blue'}
    assert client.post('/api/profile-groups', headers=headers, json={'groups': [*groups, duplicate]}).status_code == 400
    duplicate.update(label=' ', color='bad;color:red')
    assert client.post('/api/profile-groups', headers=headers, json={'groups': [*groups, duplicate]}).status_code == 422
    assert not server.state.profile_group_settings


@pytest.mark.parametrize('payload', [
    {'ssh_port': 70000},
    {'ssh_port': 'SECRET_MARKER'},
    {'qb_url': 'http://user:SECRET_MARKER@example.test'},
    {'qb_password': {'secret': 'SECRET_MARKER'}},
])
def test_validation_errors_never_reflect_credentials(context, payload):
    _, client, headers = context
    value = {'qb_password': 'SECRET_MARKER', 'ssh_password': 'SECRET_MARKER',
             'transmission_password': 'SECRET_MARKER', **payload}
    response = client.post('/api/connection', json=value, headers=headers)
    assert response.status_code == 422
    assert 'SECRET_MARKER' not in response.text
    assert all(set(row) == {'loc', 'msg'} for row in response.json()['detail'])


def test_validation_dict_keys_are_not_reflected(context):
    _, client, headers = context
    response = client.post('/api/policy', json={'sites': {'SECRET_MARKER': {'mode': 'invalid'}}}, headers=headers)
    assert response.status_code == 422 and 'SECRET_MARKER' not in response.text


@pytest.mark.parametrize('path,payload', [
    ('/api/diagnostics', {}),
    ('/api/history/record/reconcile', {}),
    ('/api/history/record/verify', {}),
    ('/api/updates/settings', {'auto_check': False, 'prereleases': False}),
    ('/api/updates/install', {'confirmation': '下载并安装', 'version': '0.1.0rc2'}),
])
def test_extracted_routes_share_token_and_running_job_guards(context, path, payload):
    server, client, headers = context
    assert client.post(path, json=payload).status_code == 403
    server.state.job = {'status': 'running'}
    assert client.post(path, headers=headers, json=payload).status_code == 409


def test_history_deletion_checks_token_and_job_before_mutation(context):
    server, client, headers = context
    server.save('execution-record.json', {'plan_id': 'record', 'status': 'done', 'removed_tasks': ['a']})
    assert client.delete('/api/history/record').status_code == 403
    server.state.job = {'status': 'running'}
    assert client.delete('/api/history/record', headers=headers).status_code == 409
    assert (server.DATA / 'execution-record.json').exists()


def test_extracted_history_uses_current_state_after_runtime_reload(context):
    server, client, _ = context
    server.state = server.State()
    server.state.report = {'plan_id': 'current', 'status': 'running', 'removed_tasks': ['a']}
    server.state.job = {'status': 'running', 'kind': 'execute'}
    headers = {'X-Local-Token': server.state.token}
    assert client.get('/api/report', headers=headers).json()['plan_id'] == 'current'
    assert client.get('/api/history/current', headers=headers).json()['summary']['status'] == 'running'
    assert client.get('/api/history/stats', headers=headers).json()['removed_tasks'] == 1


def test_reconciliation_returns_record_identity_without_repeating_cleanup(context, monkeypatch):
    import time
    server, client, headers = context
    record = {'plan_id': 'receipt', 'scope': server.cleanup_scope(), 'status': 'unknown',
              'operations': [{'kind': 'tasks', 'pending': ['a']}]}
    server.save('execution-receipt.json', record)
    calls = []
    def reconcile(value):
        calls.append('reconcile')
        value['operations'] = []
    monkeypatch.setattr(server, 'reconcile_report', reconcile)
    monkeypatch.setattr(server, 'checkpoint_report', lambda value: calls.append('checkpoint'))
    monkeypatch.setattr(server, 'store_cleanup', lambda value: calls.append('store'))
    monkeypatch.setattr(server, 'sync_qb', lambda progress: calls.append('sync'))
    monkeypatch.setattr(server, 'execute_and_sync', lambda *args: pytest.fail('must not repeat cleanup'))
    response = client.post('/api/history/receipt/reconcile', headers=headers)
    assert response.status_code == 200
    assert response.json()['kind'] == 'reconcile' and response.json()['plan_id'] == 'receipt'
    for _ in range(400):
        if server.state.job['status'] != 'running': break
        time.sleep(.005)
    assert server.state.job['status'] == 'done'
    assert calls == ['reconcile', 'checkpoint', 'store', 'sync']


def test_passwords_survive_restart_via_encrypted_store(context):
    server, client, headers = context
    payload = {
        'qb_enabled': True, 'qb_url': 'http://nas:8080', 'qb_username': 'admin', 'qb_password': 'secret-qb',
        'ssh_enabled': True, 'ssh_host': 'nas.local', 'ssh_port': 22, 'ssh_username': 'root', 'ssh_password': 'secret-ssh',
    }
    assert client.post('/api/connection', headers=headers, json=payload).status_code == 200
    assert 'secret-qb' not in (server.DATA / 'connection.json').read_text()
    assert 'secret-ssh' not in (server.DATA / 'connection.json').read_text()
    enc = (server.DATA / 'credentials.enc').read_bytes()
    assert b'secret-qb' not in enc and b'secret-ssh' not in enc

    restarted = server.State()
    assert restarted.connection.qb_password == 'secret-qb'
    assert restarted.connection.ssh_password == 'secret-ssh'

    # Removing NAS clears its saved password from the encrypted store.
    assert client.post('/api/connection', headers=headers, json={
        'qb_enabled': True, 'qb_url': 'http://nas:8080', 'qb_username': 'admin', 'qb_password': '',
        'ssh_enabled': False,
    }).status_code == 200
    restarted_after = server.State()
    assert restarted_after.connection.qb_password == 'secret-qb'
    assert restarted_after.connection.ssh_password == ''

    # Corrupted encrypted store degrades gracefully without crashing startup.
    (server.DATA / 'credentials.enc').write_bytes(b'not-a-valid-fernet-token')
    degraded = server.State()
    assert degraded.connection.qb_password == ''
    assert degraded.connection.ssh_password == ''
