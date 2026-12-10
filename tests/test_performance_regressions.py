"""Cache/concurrency invariants; no downloader or NAS writes."""
import copy
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from qbclean.models import Execute, Policy, SiteRule
from test_server import context
from test_engine import fixture_snapshot, A


def test_unchanged_data_is_bodyless_and_still_requires_local_auth(context):
    server, client, headers = context
    server.store_snapshot(fixture_snapshot())
    first = client.get('/api/data', headers=headers)
    etag = first.headers['etag']
    unchanged = client.get('/api/data', headers={**headers, 'If-None-Match': etag})
    assert unchanged.status_code == 304 and unchanged.content == b''
    assert unchanged.headers['etag'] == etag
    assert client.get('/api/data', headers={'If-None-Match': etag}).status_code == 403
    assert client.get('/api/data', headers={**headers, 'If-None-Match': 'W/' + etag}).status_code == 304
    assert client.get('/api/data', headers={**headers, 'If-None-Match': '"old", ' + etag}).status_code == 304


def test_serialized_payload_reused_across_concurrent_readers(context, monkeypatch):
    server, client, headers = context
    server.store_snapshot(fixture_snapshot())
    count = 0
    response_class = server.JSONResponse
    def encode(*a, **kw):
        nonlocal count
        count += 1
        return response_class(*a, **kw)
    monkeypatch.setattr(server, 'JSONResponse', encode)
    with ThreadPoolExecutor(max_workers=6) as pool:
        bodies = list(pool.map(lambda _: server.data_response().body, range(12)))
    assert count == 1
    assert all(b is bodies[0] for b in bodies)


def test_policy_partial_updates_protection_and_invalidates_etag(context):
    server, client, headers = context
    server.store_snapshot(fixture_snapshot())
    initial = client.get('/api/data', headers=headers)
    site = initial.json()['tasks'][0]['sites'][0]
    server.state.policy.sites[site] = SiteRule(mode='keep')
    server.state.view_cache = None
    response = client.get('/api/data?scope=policy&revision=' + initial.json()['revision'],
                          headers={**headers, 'If-None-Match': initial.headers['etag']})
    assert response.status_code == 200
    body = response.json()
    assert body['partial'] is True
    task = next(t for t in body['task_updates'] if site in t['sites'])
    assert 'selectable' in task and 'protection' in task and task['protected']
    assert response.headers['etag'] != initial.headers['etag']
    full = client.get('/api/data', headers={**headers, 'If-None-Match': response.headers['etag']})
    assert full.status_code == 200 and 'task_updates' not in full.json()


@pytest.mark.parametrize('kind', ['snapshot', 'media', 'release'])
def test_content_changes_invalidate_response_cache(context, kind):
    server, client, headers = context
    server.store_snapshot(fixture_snapshot())
    first = client.get('/api/data', headers=headers)
    if kind == 'snapshot':
        snap = copy.deepcopy(server.state.snapshot)
        snap['torrents'][0]['uploaded'] += 123
        server.store_snapshot(snap)
    elif kind == 'media':
        key = first.json()['tasks'][0]['media']['key']
        result = client.post('/api/media/confirm', headers=headers, json={'key': key, 'title': '确认标题'})
        assert result.status_code == 200
    else:
        server.state.release_mappings['TEST'] = 'ptd:chdbits'
        server.state.view_revision = 'release-new'
        server.state.view_cache = None
    updated = client.get('/api/data', headers={**headers, 'If-None-Match': first.headers['etag']})
    assert updated.status_code == 200
    assert updated.headers['etag'] != first.headers['etag']


def test_one_time_plan_cannot_be_reused_even_if_job_finishes_immediately(context, monkeypatch):
    server, _, _ = context
    plan = {'id': 'reviewed'}
    server.state.plans['reviewed'] = plan
    allocations = []
    def instant_job(*args, **kw):
        time.sleep(.02)
        allocations.append(1)
        return {'status': 'done'}
    monkeypatch.setattr(server, 'start_job', instant_job)
    barrier = threading.Barrier(2)
    def submit():
        barrier.wait()
        try:
            server.execute(Execute(plan_id='reviewed', confirmation='确认清理'))
            return 200
        except HTTPException as e:
            return e.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(submit) for _ in range(2)]
        assert sorted(f.result() for f in futures) == [200, 400]
    assert len(allocations) == 1


def test_failed_job_allocation_keeps_reviewed_plan(context, monkeypatch):
    server, _, _ = context
    server.state.plans['reviewed'] = {'id': 'reviewed'}
    def fail(*a, **kw):
        raise HTTPException(409, 'busy')
    monkeypatch.setattr(server, 'start_job', fail)
    with pytest.raises(HTTPException):
        server.execute(Execute(plan_id='reviewed', confirmation='确认清理'))
    assert 'reviewed' in server.state.plans


def test_reference_expansion_cache_stays_local_and_respects_path_changes(monkeypatch):
    from qbclean import engine
    snapshot = fixture_snapshot()
    original = engine.mapped
    calls = []
    def mapped(path, policy):
        calls.append(path)
        return original(path, policy)
    monkeypatch.setattr(engine, 'mapped', mapped)
    first = engine.file_refs(snapshot, Policy())
    snapshot['torrents'].append({**snapshot['torrents'][0], 'hash': 'copy'})
    snapshot['files']['copy'] = snapshot['files'][A]
    calls.clear()
    shared = engine.file_refs(snapshot, Policy())
    assert calls == ['/data/movie.mkv']  # all three tasks share the same expansion
    assert any('copy' in owners and A in owners for owners in shared[0].values())
    old_path = snapshot['torrents'][0]['save_path']
    moved = engine.file_refs(snapshot, Policy(path_maps=[{'from': old_path, 'to': '/new'}]))
    assert set(first[0]) != set(moved[0])
    assert any(p.startswith('/new/') for p in moved[0])
    snapshot['files'][A] = [{'name': None}]
    assert A in engine.file_refs(snapshot, Policy())[1]


def test_preflight_path_queries_scale_with_distinct_roots_not_tasks_times_files(monkeypatch):
    from qbclean import engine
    from qbclean.paths import PathIndex
    calls = []
    original = PathIndex.has_descendant
    def counted(index, path):
        calls.append(path)
        return original(index, path)
    monkeypatch.setattr(PathIndex, 'has_descendant', counted)
    for count in (200, 2000):
        calls.clear()
        snapshot = {'torrents': [{'hash': str(i), 'save_path': f'D:/data/{i % 20}'} for i in range(count)],
                    'files': {str(i): [{'name': str(i)}] for i in range(count)},
                    'disk': {'roots': ['D:/data'], 'files': []}}
        plan = {'hashes': ['0'], 'files': [{'path': f'D:/data/0/{i}'} for i in range(count)]}
        selected = engine.preflight_tasks(snapshot, Policy(), plan)
        assert len(calls) == 20
        assert {t['hash'] for t in selected} == {str(i) for i in range(count) if i % 20 == 0}


def test_discovered_roots_maps_each_distinct_path_once(monkeypatch):
    from qbclean import engine
    original = engine.mapped
    calls = []
    def counted(path, policy):
        calls.append(path)
        return original(path, policy)
    monkeypatch.setattr(engine, 'mapped', counted)
    snapshot = {'torrents': [{'save_path': 'D:/media', 'download_path': 'D:/temporary'}] * 2000}
    assert engine.discovered_roots(snapshot, Policy()) == ['d:/media', 'd:/temporary']
    assert sorted(calls) == ['D:/media', 'D:/temporary']


def test_task_detail_reuses_references_and_pages_all_declared_files(context, monkeypatch):
    server, client, headers = context
    snapshot = fixture_snapshot()
    snapshot['files'][A] = [{'name': f'file-{i:04d}.mkv', 'size': i} for i in range(430)]
    server.store_snapshot(snapshot)
    server.data()
    calls = []
    original = server.file_refs
    def record(snap, *args, **kwargs):
        calls.append(len(snap['torrents']))
        return original(snap, *args, **kwargs)
    monkeypatch.setattr(server, 'file_refs', record)
    pages = [client.get(f'/api/task/{A}?offset={i}&limit=200', headers=headers).json() for i in (0, 200, 400)]
    assert [len(p['files']) for p in pages] == [200, 200, 30]
    assert all(p['total'] == 430 for p in pages) and calls == [1, 1, 1]
    assert len({f['path'] for p in pages for f in p['files']}) == 430
    snapshot = copy.deepcopy(snapshot)
    snapshot['torrents'][0]['save_path'] = '/moved'
    server.store_snapshot(snapshot)
    value = client.get(f'/api/task/{A}', headers=headers).json()
    assert all(f['path'].startswith('/moved/') for f in value['files'])
    assert client.get('/api/task/gone', headers=headers).status_code == 404
    assert client.get(f'/api/task/{A}?offset=-1', headers=headers).status_code == 422


def test_compressed_data_is_cached_and_encoding_variants_have_distinct_etags(context, monkeypatch):
    server, client, headers = context
    server.store_snapshot(fixture_snapshot())
    count = 0
    original = server.gzip.compress
    def compress(*args, **kwargs):
        nonlocal count
        count += 1
        return original(*args, **kwargs)
    monkeypatch.setattr(server.gzip, 'compress', compress)
    compressed = client.get('/api/data', headers={**headers, 'Accept-Encoding': 'gzip'})
    plain = client.get('/api/data', headers={**headers, 'Accept-Encoding': 'gzip;q=0, identity'})
    assert compressed.json() == plain.json()
    assert compressed.headers['etag'] != plain.headers['etag']
    assert compressed.headers['content-encoding'] == 'gzip'
    assert plain.headers.get('content-encoding') is None
    assert compressed.headers['vary'] == 'Accept-Encoding'
    assert int(compressed.headers['content-length']) < int(plain.headers['content-length'])
    for _ in range(3):
        response = client.get('/api/data', headers={**headers, 'Accept-Encoding': 'gzip', 'If-None-Match': compressed.headers['etag']})
        assert response.status_code == 304 and not response.content
    assert count == 1
    assert not server.accepts_gzip('gzip;q=0, *;q=1')
    assert not server.accepts_gzip('gzip;q=bad')
